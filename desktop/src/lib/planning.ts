// How PockPock Agent plans a task (Settings.agentPlanner):
// - 'auto' (the default): the strongest installed model plans the task in checked steps, chosen by the
//   planner service (a cloud model only when the user picks one here);
// - 'one': one model plans and does the whole task (the editable plan);
// - a model name: that model plans in steps.
// The model in the composer's model menu does the steps; OpenClaw does the steps that need a shell, the
// browser, apps, skills or MCP servers.
import type { Settings } from './types'

export const AUTO_PLANNER = 'auto'
export const ONE_MODEL = 'one'

/** The saved planning choice; empty or missing (settings from before 0.2.17) means Automatic. */
export function plannerSetting(settings: Settings): string {
  return settings.agentPlanner || AUTO_PLANNER
}

/** What a turn sends as its planner: undefined plans with one model, otherwise 'auto' or a model name. */
export function plannerFor(settings: Settings): string | undefined {
  const choice = plannerSetting(settings)
  return choice === ONE_MODEL ? undefined : choice
}
