export const meta = {
  name: 'diamond',
  description: 'Plan, build in a worktree, verify twice independently, repair up to 3 rounds',
  phases: [{ title: 'Plan' }, { title: 'Build' }, { title: 'Verify' }],
}

const str = { type: 'string' }
const PLAN = { type: 'object', required: ['slug', 'plan', 'acceptance'],
  properties: { slug: str, plan: str, acceptance: { type: 'array', items: str } } }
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
  `Read the code and plan this task. Do not edit files. Keep the plan under 400 words. acceptance = shell commands that must exit 0. slug = short kebab-case name.\n\nTASK: ${task}`,
  { label: 'plan', phase: 'Plan', schema: PLAN, model: 'opus', effort: 'medium' })
if (!plan) return { status: 'ERROR', reason: 'planner returned nothing' }
const spec = `PLAN:\n${plan.plan}\nACCEPTANCE:\n${plan.acceptance.join('\n')}`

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
    look('spec: run every acceptance command. Is each requirement met? Were tests weakened or skipped?'),
    look('attack: try to break it with edge cases, concurrency, bad input and failure paths.'),
  ])
  if (votes.some(v => !v)) return { status: 'UNVERIFIED', reason: 'a verifier did not finish', build, base }
  findings = votes.flatMap(v => v.findings).slice(0, 12)
  if (votes.every(v => v.pass) && findings.length === 0) return { status: 'VERIFIED', rounds: round, build, base }
  log(`Round ${round}: ${findings.length} findings`)
}
return { status: 'NEEDS_HUMAN', build, base, findings }
