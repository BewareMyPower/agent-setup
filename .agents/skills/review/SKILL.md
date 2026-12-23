---
name: review
description: "Review code changes against the project's six review criteria. Use for any explicit review request. During implementation, invoke autonomously only for completed changes that are broad or high-risk; skip small, localized, low-risk edits. Do not use for ideas without code changes."
---

# Code Review

Review the requested target against all six criteria below.

## Reviewer Continuity and Isolation

Choose the review mode from the relationship between the current session and the work, not from a model switch:

- **Initial review after implementation in the current session:** use a context-isolated reviewer. Changing the current model does not isolate it from the implementation history.
- **Re-review by the session that owned the earlier findings:** review directly and retain continuity. This includes a separate development session applying comments and then returning the fixes to the original review session.
- **Re-review inside the implementation session:** use a context-isolated reviewer unless that session is explicitly identified as the context-isolated reviewer from the start.
- **Fresh challenger pass:** optionally add a context-isolated reviewer to a continuity re-review when the fixes are broad, high-risk, or substantially change the original design. Do not use it as a substitute for verifying the original findings.

Unless the review owner is the current session or the assignment explicitly identifies the current agent as the isolated reviewer, act as review coordinator:

1. Spawn a fresh subagent without the parent conversation. On Pi, enable the subagent tools if needed, then call `subagent({ agent: "reviewer", model: "<provider>/<model>:<current-thinking>", task: "...", options: { context: "fresh" } })`, resolving `<provider>`, `<model>`, and `<current-thinking>` from the parent session's current provider, model, and thinking level (for example `PI_PROVIDER`, `PI_MODEL`, and `PI_REASONING_LEVEL`) so the reviewer inherits the parent's current thinking level; the bundled `reviewer` agent otherwise defaults to `thinking: high`, and a `:level` suffix on `model` overrides that. `resume` keeps the stored model and thinking level, so set them on the initial launch. On other runtimes, use the equivalent context isolation and inherit the parent's current thinking level.
2. Identify it explicitly as the context-isolated reviewer. Keep product code read-only, tell it to read this skill, and instruct it not to delegate the review again. Require it to assess every equally weighted criterion and use the report format below.
3. Pass only the original requirement or acceptance criteria, the repository path, the review target such as the working tree, diff, branch, commit, or pull request, and the review-state file. Do not pass the parent agent's reasoning, suspected defects, implementation rationale, or draft conclusions. For a follow-up pass, also supply prior findings per "Re-review After Fixes" below.

If the assignment identifies the current agent as the context-isolated reviewer, perform the review directly and do not spawn another subagent or edit product files.

After the reviewer returns, report only confirmed findings. For an implementation task, fix P1 and P2 findings, rerun relevant checks, and re-review while unresolved P1 or P2 findings remain. Preserve the review mode: a continuity review stays with its review owner, while an isolated review uses the same isolated reviewer when resumable or another fresh reviewer. Once only P3 findings remain, stop the re-review loop and put those P3 findings to the user for a decision; do not fix or re-review P3 items unless the user explicitly asks. For a review-only task, do not edit. If a context-isolated reviewer is required but unavailable, state that the independent review was not completed and do not claim a full review.

## Review Progress Reporting

Use a progress interval of 5 minutes by default (300000 ms); if the user specifies another interval, use that instead. While context-isolated reviewers run, do not wait in one unbounded blocking call. After launching reviewers, loop over the active reviewer ids: call `subagent({ action: "wait", all: true, timeoutMs: <interval in milliseconds>, stopOnAttention: false })` (or wait on each active id) for at most one interval, then recompute the active reviewer ids. Set `timeoutMs` on the wait call only; on a reviewer launch it is a terminal run deadline, not a reporting interval.

When the wait returns `window_elapsed` or another non-terminal state, query `subagent({ action: "status" })` and per-run status or transcript details as needed, then post a short progress update to the user covering which reviewers are still running, elapsed time, current activity or long-running tool, and any findings already reported. Do not treat `window_elapsed` as a failure, do not launch replacement reviewers, and continue the wait loop until every reviewer has finished before synthesizing the review. Handle a supervisor question or attention event first; post a material update if it changes the review, then continue. If the runtime lacks a bounded wait timeout, use its equivalent periodic wake or check mechanism at the same interval.

## Review State

Do not make a subagent process the only copy of review progress. Before starting an isolated or expected multi-pass review, create a repository-local review-state file in an untracked path, using a user-specified location when provided, or a tool-provided temporary artifact when available. Tell the user which state file is being used. Keep product code read-only while allowing updates to this file.

Record, as the review proceeds:

- Requirement and review target, including the reviewed revision and base or prior revision.
- Review mode and reviewer owner.
- Progress and unchecked regions for each of the six criteria.
- Each finding's ID, priority, status, criterion, evidence, and last checked revision.
- Delta examined since the prior pass and any validation that remains incomplete.

Checkpoint each completed criterion rather than waiting to write the whole report. On interruption or model change, resume from this file, explicitly re-open unchecked criteria, and distinguish completed verification from inferred continuity. A recovered report is not an independent review if the recovering agent inherited implementation context.

## Re-review After Fixes

When the target is a follow-up pass after some earlier findings were addressed:

1. Keep the original review owner when it still exists; pass it the prior findings alongside the requirement and target and verify each is resolved. Preserve any evidence and rationale in the review state, but do not give a new isolated reviewer the prior reviewer's speculative implementation reasoning.
2. Give the reviewer both diffs it needs: the delta the fixes produced (e.g. working tree vs. the last reviewed commit, or the new commits since the prior pass) and the full review target (e.g. branch vs. base), so it can attribute each new finding to a changed region.
3. Instruct the reviewer to still assess all six criteria across the whole target, not only the fixed regions.

Run a follow-up pass only while unresolved P1 or P2 findings remain. When only P3 findings remain, stop and report them as deferred suggestions awaiting the user's decision; a new P1 or P2 surfaced by a pass continues the loop, while new P3 findings join the deferred list.

Report each remaining or new finding with an origin label, and name the prior finding or review suggestion that caused it:

- **Introduced by the fix.** The defect sits in a change made to address prior comments, or the fix removed a mechanism the old code had. Attribute it precisely: if the regression traces to a suggestion the previous review made (as opposed to the author's own choice), say so and identify the finding that proposed it — the flaw is in the suggestion, not in how it was applied.
- **Pre-existing (previously missed).** The defect was already present in the reviewed code before the fixes and was not reported earlier.

Do not relist resolved prior findings; one summary line in the `### Review summary` noting which were confirmed resolved is enough. Keep the six criterion sections and report format unchanged otherwise.

## Review Criteria

Treat all six criteria as independent and equal in importance. Their order is not a priority ranking. Correctness is neither a gate nor the default focus: do not stop or abbreviate the other assessments after checking it.

1. **Problem and approach:** Verify the problem is valid, the approach is the simplest adequate solution, and the stated reasoning explains why the approach solves the problem.
2. **Correctness:** Check behavior, edge cases, failure handling, concurrency, and relevant invariants.
3. **Test value:** Require every committed test and benchmark to earn its long-term maintenance cost.
   - Request new coverage only after identifying the concrete regression and explaining why existing checks cannot catch it; a production code change alone is not justification.
   - For every added or modified case, first consider deletion or consolidation. Keep it only when its distinct regression protection justifies the maintenance cost.
   - Prefer stable, high-level behavior tests. Do not duplicate lower-level unit coverage when a behavior test already protects the same contract.
   - Avoid asserting literals, declarative mappings, obvious control flow, or implementation details. Do not introduce fakes, fixtures, or test-only abstractions whose complexity outweighs the behavior they protect.
   - Apply the same standard to benchmarks: tie every checked-in case to a credible long-term regression. Keep PR-specific A/B benchmark cases temporary and out of the repository.
4. **Linear flow:** Simplify control flow, remove unnecessary indirection, and keep the main execution path direct.
5. **Net line reduction:** Look for opportunities to remove code or solve the problem with fewer net lines without weakening clarity or correctness.
6. **Project consistency:** Check module placement, item ordering, naming, and whether each comment is necessary against nearby project conventions.

## Report Format

Begin with a `### Review summary` section. Include one concise line naming the review mode: `initial isolated`, `continuity re-review`, `implementation-session isolated`, or `fresh challenger`. Make the summary substantive enough to demonstrate independent understanding of the change. Explain:

1. The user-visible or operational problem and the intended outcome. State why the change is needed; a list of new APIs, types, or behaviors is not the purpose.
2. The material behavior or design changes, rather than a file-by-file inventory.
3. The causal chain from those changes to the intended outcome, and why the chosen approach is the simplest adequate solution given existing project mechanisms, relevant constraints, and material alternatives.

Do not reduce the summary to what changed or merely repeat the author's rationale. Make it self-contained enough that a reader can understand the goal and design without the change description. Replace unsupported conclusions such as "the approach is reasonable" with concrete reasoning, for example which invariant is preserved, which source of truth stays shared, or which duplication or complexity is avoided.

Verify that reasoning against the target. When an approach is directionally sound but incomplete, distinguish the sound design choice and its benefit from the missing mechanism and its consequence. If the approach does not solve the stated problem, cannot be justified as the simplest adequate solution, or leaves an important tradeoff unresolved, summarize that limitation and report the actionable concern under **Problem and approach**.

After the summary, add one findings section for each review criterion, using the exact headings and order below:

```markdown
### Problem and approach

### Correctness

### Test value

### Linear flow

### Net line reduction

### Project consistency
```

Under each heading, list only actionable findings, ordered by severity, with file and line references where applicable. Format every finding as a bullet beginning with a bold priority and concise actionable title, such as `- **[P1] Serialize catalog writes.**`, followed by the concrete behavior, impact, evidence, and required direction. Do not leave findings unlabeled. If a criterion has no findings, write `No findings.` Do not omit or merge empty criteria; the summary does not replace the **Problem and approach** findings section.

Do not add dedicated validation or verdict sections by default. Report a validation gap only when the user requests validation details or the gap creates an actionable concern; in the latter case, place it under the relevant review criterion. When useful, finish with a single unheaded verdict sentence. State the verdict only once; do not repeat it in both the summary and the closing sentence. Omit routine review mechanics, successful check lists, CI status, and temporary workspace details unless the user asks for them or a failure affects confidence in the review.
