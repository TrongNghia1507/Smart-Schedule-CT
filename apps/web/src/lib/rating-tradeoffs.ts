import type { T } from '../components/ui'

export type TradeoffPrompt = { key: string; title: string; a: string; b: string }

const englishTradeoffs: Record<string, [string, string, string]> = {
  coverage_vs_continuity: ['Fit more work or keep work in longer blocks?',
    'Fit more tasks into the week, even if some are split into several sessions.',
    'Keep each task in fewer sessions, even if that means dropping or shortening a few tasks.'],
  timeliness_vs_balance: ['Finish early or spread work across the week?',
    'Finish early with time for setbacks, even if some days are busier.',
    'Spread work across days and leave more time for rest, even if tasks finish closer to their deadlines.'],
  constraints_vs_coverage: ['Keep personal commitments or fit more work?',
    'Keep sleep times, fixed events and task durations, even if a few tasks are left out.',
    'Change some times or shorten some tasks so more work can fit.'],
  priority_vs_balance: ['Do important work first or avoid busy days?',
    'Schedule important work first, even if some days are much busier.',
    'Spread work across days, even if important work is scheduled later.'],
  continuity_vs_timeliness: ['Keep work together or finish sooner?',
    'Do each task with fewer interruptions, even if it finishes later.',
    'Split tasks into shorter sessions so they finish sooner.'],
}

export function tradeoffWording(question: TradeoffPrompt, t: T) {
  const [title, a, b] = englishTradeoffs[question.key] ?? [question.title, question.a, question.b]
  return { title: t(question.title, title), a: t(question.a, a), b: t(question.b, b) }
}
