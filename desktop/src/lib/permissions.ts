// What each permission mode allows, as shown in the pickers and the inspector.
import type { AgentPermission, ClawPermission } from './types'

export const CLAW_PERMISSION: Record<ClawPermission, { title: string; detail: string }> = {
  ask: { title: 'Ask first', detail: 'Every action waits for you to allow or deny it.' },
  auto: { title: 'Auto-approve safe', detail: 'Reading files and read-only commands run on their own. Everything else asks.' },
  full: { title: 'Full access', detail: 'Nothing asks. The agent can run any command and change any file on this PC.' },
  'full-auto': { title: 'Full auto', detail: 'Full access, and it keeps going on its own: it does not stop to ask questions, and may run for up to 4 hours.' },
}
export const AGENT_PERMISSION: Record<AgentPermission, { title: string; detail: string }> = {
  // PockPock Agent's permission also sets OpenClaw's for the steps it does (step_delegate.py: ask, auto, full).
  default: { title: 'Default', detail: 'PockPock only reads. OpenClaw asks you before every action it takes.' },
  'auto-review': { title: 'Auto-review', detail: 'Changes inside the task folder; risky actions ask first. OpenClaw runs read-only commands on its own and asks for the rest.' },
  'full-access': { title: 'Full access', detail: 'Edits inside the task folder without asking, and OpenClaw runs any command on this PC without asking.' },
}
