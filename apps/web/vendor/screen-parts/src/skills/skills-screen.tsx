'use client';

import { useState } from 'react';
import { Message } from '../widgets/message';
import { Button, controlBox, cx, focusRing, panel, smallLabel } from '../ui';
import { readRunsIn, startSkillIfAllowed, type Skill, type StartSkill } from './where';

interface Props {
  /** Every skill the product has. The screen lists all of them. */
  skills: Skill[];
  /** Where the product says it is running. Only "gcp" means GCP; anything else is local. */
  runsIn: unknown;
  /** The full image of the orange character. The product's bundler supplies the address of assets/skills-character.webp. */
  characterSrc: string;
  /** In GCP only: hands the skill and the person's message on. Not built or exercised before GCP is deployed. */
  onStart?: StartSkill;
}

/**
 * The Skills screen: a chat-like screen that lists all the skills. Its first check is where the product runs.
 * When local it does nothing: no skill can be started and no call is made.
 */
export function SkillsScreen({ skills, runsIn, characterSrc, onStart }: Props) {
  const where = readRunsIn(runsIn);
  const local = where === 'local';
  const [chosen, setChosen] = useState<string>('');
  const [message, setMessage] = useState('');
  const [said, setSaid] = useState<Array<{ who: 'you' | 'skills'; words: string }>>([]);
  const skill = skills.find((s) => s.id === chosen);
  const offWhy = 'Skills are off on this computer. They run only in the GCP deployment.';

  const send = () => {
    if (local || !skill || !message.trim()) return;
    const handedOn = startSkillIfAllowed(runsIn, skill, message.trim(), onStart);
    setSaid((s) => [...s, { who: 'you', words: message.trim() }, { who: 'skills', words: handedOn ? `Starting ${skill.name}.` : `${skill.name} cannot be started from this screen yet.` }]);
    setMessage('');
  };

  return (
    <div data-screen="skills" data-runs-in={where} className="flex w-full min-w-0 flex-col gap-4 sm:flex-row sm:items-start">
      <section aria-label="All skills" className={cx(panel, 'flex w-full flex-col gap-2 p-4 sm:w-80 sm:shrink-0')}>
        <h2 className="font-display text-lg font-semibold text-ink">Skills <span className="font-sans text-sm font-normal text-muted">({skills.length})</span></h2>
        {skills.length === 0 ? <p className="font-sans text-sm text-muted">This product has no skills yet.</p> : null}
        <ul data-skill-list className="m-0 flex list-none flex-col gap-1 p-0">
          {skills.map((s) => (
            <li key={s.id}>
              <button
                type="button"
                data-skill={s.id}
                disabled={local}
                aria-pressed={chosen === s.id}
                aria-describedby={local ? 'skills-off-why' : undefined}
                className={cx('flex min-h-11 w-full flex-col items-start gap-0.5 rounded-lg border px-3 py-2 text-left font-sans disabled:cursor-not-allowed disabled:opacity-60', chosen === s.id ? 'border-skills bg-skills-tint' : 'border-line bg-panel', focusRing)}
                onClick={() => { if (!local) setChosen(s.id); }}
              >
                <span className="text-base font-semibold text-ink sm:text-sm">{s.name}</span>
                <span className="text-sm text-muted">{s.what}</span>
              </button>
            </li>
          ))}
        </ul>
      </section>
      <section aria-label="Conversation" className={cx(panel, 'flex min-h-96 w-full min-w-0 flex-1 flex-col gap-4 p-4')}>
        <div className="flex flex-col items-center gap-2 py-4 text-center">
          <img src={characterSrc} alt="The Skills character" className="size-28 rounded-3xl" />
          <h2 className="font-display text-xl font-semibold text-ink">{skill ? skill.name : 'What would you like to do?'}</h2>
          <p className="font-sans text-sm text-muted">{skill ? skill.what : 'Choose a skill from the list, then say what you need.'}</p>
        </div>
        {local ? (
          <Message kind="information" title="This product is running on this computer, so Skills do nothing here.">
            <p id="skills-off-why">{offWhy} The list shows what will be available there.</p>
          </Message>
        ) : null}
        <ol data-conversation className="m-0 flex flex-1 list-none flex-col gap-2 p-0" aria-live="polite">
          {said.map((line, i) => (
            <li key={i} className={cx('max-w-prose rounded-xl px-3 py-2 font-sans text-base text-ink sm:text-sm', line.who === 'you' ? 'self-end bg-action-tint' : 'self-start bg-skills-tint')}>
              <span className={smallLabel}>{line.who === 'you' ? 'You' : 'Skills'} </span>{line.words}
            </li>
          ))}
        </ol>
        <form className="flex flex-col gap-2 sm:flex-row sm:items-end" onSubmit={(e) => { e.preventDefault(); send(); }}>
          <label htmlFor="skills-message" className="flex min-w-0 flex-1 flex-col gap-1 font-sans text-sm font-semibold text-ink">
            Message
            <textarea id="skills-message" data-skills-message className={cx(controlBox, 'field-sizing-content max-h-40 min-h-11 w-full font-normal')} value={message} disabled={local || !skill} aria-describedby={local ? 'skills-off-why' : undefined} placeholder={local ? '' : skill ? `Say what you need from ${skill.name}` : 'Choose a skill first'} onChange={(e) => { if (!local) setMessage(e.target.value); }} />
          </label>
          <Button type="submit" look="main" data-action="start-skill" disabled={local || !skill || !message.trim()}>Send</Button>
        </form>
        {!local && !skill ? <p className="font-sans text-sm text-muted">Send is off: choose a skill first.</p> : null}
      </section>
    </div>
  );
}
