/**
 * The first thing the Skills screen checks: is the product running locally or in GCP?
 * Only the exact word "gcp" from the product means GCP. Anything else, including nothing at all, is treated as
 * local, and when local the Skills screen does nothing.
 */
export type RunsIn = 'local' | 'gcp';

export function readRunsIn(value: unknown): RunsIn {
  return value === 'gcp' ? 'gcp' : 'local';
}

export interface Skill {
  id: string;
  name: string;
  /** What it does, in a line. */
  what: string;
}

export type StartSkill = (skill: Skill, message: string) => void | Promise<void>;

/**
 * The one door a skill is started through. When the product is local it returns without calling anything.
 * Returns whether the start was handed on.
 */
export function startSkillIfAllowed(runsIn: unknown, skill: Skill, message: string, start: StartSkill | undefined): boolean {
  if (readRunsIn(runsIn) !== 'gcp' || !start) return false;
  void start(skill, message);
  return true;
}
