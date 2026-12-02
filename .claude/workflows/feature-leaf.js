export const meta = {
  name: 'feature-leaf',
  description: 'Leaf feature: plan, implement, review with verify-code; at most 3 implement-review rounds',
  whenToUse: 'A change whose files are all leaf in docs/agentic/architecture-map.md. Args: {task, runId}.',
  phases: [
    { title: 'Plan', detail: 'planner writes docs/agentic/runs/<runId>/plan.md and classifies scope' },
    { title: 'Build', detail: 'implementer, then reviewer; FAIL loops back, max 3 rounds' },
  ],
}

// Graph: docs/agentic/workflows/feature-leaf.md. No Date.now() in scripts: pass runId in args.
const task = typeof args === 'string' ? args : (args && args.task)
const runId = (args && args.runId) || 'run'
if (!task) throw new Error('feature-leaf needs args.task (or a task string)')

const MAX_ROUNDS = 3
const planPath = `docs/agentic/runs/${runId}/plan.md`

const PLAN = {
  type: 'object',
  required: ['scope', 'blocked', 'corePaths', 'plan'],
  properties: {
    scope: { type: 'string', enum: ['leaf', 'core'] },
    blocked: { type: 'string', description: 'empty, or why user approval is needed' },
    corePaths: { type: 'array', items: { type: 'string' } },
    plan: { type: 'string' },
  },
}

const REVIEW = {
  type: 'object',
  required: ['verdict', 'report', 'fixNext'],
  properties: {
    verdict: { type: 'string', enum: ['PASS', 'FAIL'] },
    report: { type: 'string', description: 'the review block exactly as reviewer.md specifies' },
    fixNext: { type: 'array', items: { type: 'string' } },
  },
}

phase('Plan')
const plan = await agent(
  `Plan this task for hoi4-agent-harness. Run id: ${runId}. Write the plan to ${planPath}.\n\nTask: ${task}`,
  { agentType: 'planner', schema: PLAN, label: 'plan' },
)
if (!plan) return { status: 'stopped', reason: 'planner returned nothing' }
if (plan.blocked) return { status: 'blocked', reason: plan.blocked, plan: plan.plan }
if (plan.scope !== 'leaf') {
  return { status: 'core', reason: 'touches core: use docs/agentic/workflows/core-change.md',
           corePaths: plan.corePaths, plan: plan.plan }
}

phase('Build')
let feedback = ''
let review = null
for (let round = 1; round <= MAX_ROUNDS; round++) {
  const built = await agent(
    `Implement the plan in ${planPath} (leaf scope, no approval needed).` +
      (feedback ? `\n\nReviewer feedback from round ${round - 1}; fix exactly these:\n${feedback}` : ''),
    { agentType: 'implementer', label: `implement ${round}` },
  )
  if (!built) return { status: 'stopped', reason: `implementer returned nothing in round ${round}` }

  review = await agent(
    `Review the change for run ${runId}. Task: ${task}\nPlan: ${planPath}\n` +
      `Implementer's report:\n${built}\n\nRun verify-code (and the others if the diff needs them).`,
    { agentType: 'reviewer', schema: REVIEW, label: `review ${round}` },
  )
  if (!review) return { status: 'stopped', reason: `reviewer returned nothing in round ${round}` }
  log(`round ${round}: ${review.verdict}`)
  if (review.verdict === 'PASS') {
    return { status: 'pass', rounds: round, review: review.report,
             next: 'main session: graphify update . then show Xocas the diff' }
  }
  feedback = review.fixNext.join('\n')
}

return { status: 'fail', rounds: MAX_ROUNDS, review: review && review.report,
         next: 'stop and report; nothing is committed' }
