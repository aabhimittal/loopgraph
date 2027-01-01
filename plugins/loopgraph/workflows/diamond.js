export const meta = {
  name: 'diamond',
  description: 'Plan, build in a worktree, verify twice independently, repair up to 3 rounds',
  phases: [{ title: 'Plan' }, { title: 'Build' }, { title: 'Verify' }],
}

const str = { type: 'string' }
const PLAN = { type: 'object', required: ['slug', 'plan', 'acceptance', 'still_works'],
  properties: { slug: str, plan: str, acceptance: { type: 'array', items: str }, still_works: { type: 'array', items: str } } }
const BUILD = { type: 'object', required: ['branch', 'base_sha', 'head_sha'],
  properties: { branch: str, base_sha: str, head_sha: str } }
const VERDICT = { type: 'object', required: ['pass', 'findings'], properties: {
  pass: { type: 'boolean' },
  findings: { type: 'array', items: { type: 'object', required: ['issue', 'evidence'],
    properties: { file: str, issue: str, evidence: str } } } } }

const task = typeof args === 'string' ? args : JSON.stringify(args ?? '')
if (!task || task === '""') return { status: 'ERROR', reason: 'Usage: /loopgraph:diamond <task>' }

phase('Plan')
const plan = await agent(
  `Read the code and plan this task. Do not edit files. Keep the plan under 400 words. slug = short kebab-case name.

Write two lists of shell commands that must exit 0 when the work is done. Use inline scripts where no test covers the case.
- acceptance: prove the task is done. Each one fails on the code as it is now. Cover every case the task describes, including its edges, not only its example.
- still_works: prove nothing else broke. Each one passes on the code as it is now. Include the existing tests. Then name the two or three most likely fixes. For each, ask what it would need from the input, or change in the output, that today's code does not: indexing, a second pass, an order, a type. Add a command that would expose it, unless an existing test already does.
Run every command now and fix or drop any that does not behave as described. Leave a list empty only if nothing fits it, and say why in the plan.

TASK: ${task}`,
  { label: 'plan', phase: 'Plan', schema: PLAN, model: 'opus', effort: 'medium' })
if (!plan) return { status: 'ERROR', reason: 'planner returned nothing' }
if (!plan.acceptance.length && !plan.still_works.length) return { status: 'ERROR', reason: 'the plan has no check that could prove the work' }
const spec = `PLAN:\n${plan.plan}\nACCEPTANCE (fails before the change, must pass after):\n${plan.acceptance.join('\n')}\nSTILL WORKS (passes before the change, must pass after):\n${plan.still_works.join('\n')}`

let base = null, head = null, build = null, findings = []
for (let round = 1; round <= 3; round++) {
  phase('Build')
  const from = head ? `Start with: git checkout -b lg/${plan.slug}-r${round} ${head}\nFix ONLY these findings:\n${JSON.stringify(findings)}`
                    : `Start with: git checkout -b lg/${plan.slug}-r1. Report the starting commit as base_sha.`
  build = await agent(`${from}\n\n${spec}\n\nDo not change existing tests. Add tests for new behavior. Commit when done.`,
    { label: `build r${round}`, phase: 'Build', schema: BUILD, agentType: 'loopgraph:builder',
      model: 'opus', effort: 'medium', isolation: 'worktree' })
  if (!build) return { status: 'ERROR', reason: `builder failed in round ${round}` }
  base = base ?? build.base_sha
  head = build.head_sha

  phase('Verify')
  const look = lens => () => agent(
    `You did not write this change. Check out ${head} detached and review ${base}..${head}. Never fix or commit anything.\n${spec}\n\nYOUR LENS: ${lens}`,
    { label: `${lens.split(':')[0]} r${round}`, phase: 'Verify', schema: VERDICT, agentType: 'loopgraph:verifier',
      model: 'sonnet', effort: 'medium', isolation: 'worktree' })
  const votes = await parallel([
    look('spec: run every ACCEPTANCE and STILL WORKS command. Is each requirement met? Were tests weakened or skipped?'),
    look('attack: try to break it with edge cases, concurrency, bad input and failure paths.'),
  ])
  if (votes.some(v => !v)) return { status: 'UNVERIFIED', reason: 'a verifier did not finish', build, base }
  findings = votes.flatMap(v => v.findings).slice(0, 12)
  if (votes.every(v => v.pass) && findings.length === 0) return { status: 'VERIFIED', rounds: round, build, base }
  log(`Round ${round}: ${findings.length} findings`)
}
return { status: 'NEEDS_HUMAN', build, base, findings }
