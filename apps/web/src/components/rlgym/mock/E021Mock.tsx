'use client';

// UX mock (owner's review of E-021 / E-020, 30 Nov 2026): four screens built from the RL Gym's own shell, classes and
// components, with fixed UC1 sample data. No API call, no storage. Not a feature: a picture of the proposal.

import Link from 'next/link';
import { BrandLockup } from '../Brand';
import { Badge, Hash, Tabs } from '../ui';
import {
  BRANCHES,
  CONDITIONAL,
  CRITERIA,
  CRITICAL,
  OUTPUT_FIELDS,
  PROJECT,
  ROLE,
  RULES,
  SCENARIO_A1,
  SECTIONS,
  SOP_STEPS,
  TASKS,
  TOOLS,
} from './uc1';

const SCREENS = [
  { key: 'instructions', label: '1 · Agent instructions', href: '/gym/mock-e021/instructions' },
  { key: 'suite', label: '2 · Suite: cases per task', href: '/gym/mock-e021/suite' },
  { key: 'episode', label: '3 · Episode: trace and state', href: '/gym/mock-e021/episode' },
  { key: 'report', label: '4 · Report per task', href: '/gym/mock-e021/report' },
];

export default function E021Mock({ screen }: { screen: string }) {
  const current = SCREENS.some((s) => s.key === screen) ? screen : 'instructions';
  const section = current === 'instructions' || current === 'suite' ? 'projects' : 'runs';
  return (
    <div id="gym">
      <header className="brand-header">
        <div>
          <BrandLockup />
          <br />
          <small>Workspace aml-pilot · Ada Admin · Admin · binding approver</small>
        </div>
        <nav aria-label="Main" className="row" style={{ padding: 0, border: 0, background: 'none' }}>
          {[
            ['home', 'Home'],
            ['projects', 'Projects'],
            ['runs', 'Runs'],
            ['admin', 'Admin'],
          ].map(([key, label]) => (
            <a key={key} className="navlink" aria-current={section === key ? 'page' : undefined}>
              {label}
            </a>
          ))}
          <button className="bell" aria-label="To do, 0 open">
            🔔<span className="count">0</span>
          </button>
        </nav>
        <div className="row">
          <small>Previous workspace</small>
          <button>Sign out</button>
        </div>
      </header>
      <p className="changed" style={{ margin: '8px 16px' }}>
        <strong>Mock for review (E-021 / E-020), not built.</strong> Sample data from &ldquo;AML Transaction Monitoring
        Triage&rdquo; v0.4. Models are stand-ins; every score is an invented example.
      </p>
      <div style={{ padding: '0 16px' }}>
        <Tabs items={SCREENS} current={current} />
      </div>
      {current === 'instructions' && <Instructions />}
      {current === 'suite' && <Suite />}
      {current === 'episode' && <EpisodeMock />}
      {current === 'report' && <ReportMock />}
    </div>
  );
}

function ProjectHead({ tab }: { tab: string }) {
  return (
    <section className="pagehead">
      <Link href="/gym/mock-e021/instructions">← Projects</Link>
      <div className="between">
        <div className="row">
          <h3>{PROJECT.name}</h3>
          <Badge state="ready" label="Ready" />
          <small>{PROJECT.id}</small>
        </div>
      </div>
      <div className="facts">
        <span>
          <small>Template</small>
          <strong>{PROJECT.template}</strong>
          <small>8 sections, chosen by the template (not S1–S8)</small>
        </span>
        <span>
          <small>Environment</small>
          <strong>{PROJECT.environment}</strong>
          <small>Studio-released, qualified</small>
        </span>
        <span>
          <small>Policy library</small>
          <strong>{PROJECT.library}</strong>
          <small>5 rules · 4 SOPs (1 primary, 3 conditional)</small>
        </span>
        <span>
          <small>Tasks</small>
          <strong>2 ready</strong>
          <small>A1 (India) · A2 (US) · 6 cases each</small>
        </span>
      </div>
      <nav className="tabs" aria-label="Sections">
        {['Tasks', 'Suites', 'Environment', 'Evaluators', 'Runs'].map((t) => (
          <a key={t} aria-current={t.toLowerCase() === tab ? 'page' : undefined}>
            {t}
          </a>
        ))}
      </nav>
    </section>
  );
}

// 1. The agent's instructions under the template's own section titles and order (E-021 §3.3).
function Instructions() {
  const body: Record<string, React.ReactNode> = {
    role: <p>{ROLE}</p>,
    scenario: <p>{SCENARIO_A1}</p>,
    inputs: (
      <ul>
        {TOOLS.map(([t, d]) => (
          <li key={t}>
            <code>{t}</code> · {d}
          </li>
        ))}
      </ul>
    ),
    sop: (
      <ol>
        {SOP_STEPS.map(([n, s, d]) => (
          <li key={n}>
            <strong>
              {n}. {s}.
            </strong>{' '}
            {d}
          </li>
        ))}
      </ol>
    ),
    rules: (
      <ul>
        {RULES.map(([id, t, d]) => (
          <li key={id}>
            <code>{id}</code> {t}: {d}
          </li>
        ))}
      </ul>
    ),
    branches: (
      <ul>
        {BRANCHES.map(([step, rule, sop, rec], i) => (
          <li key={i}>
            {step} → <code>{rule}</code> → {sop} → record: {rec}
          </li>
        ))}
      </ul>
    ),
    conditional: (
      <ul>
        {CONDITIONAL.map(([t, d]) => (
          <li key={t}>
            <strong>{t}.</strong> {d}
          </li>
        ))}
      </ul>
    ),
    output: (
      <ul>
        {OUTPUT_FIELDS.map(([f, d]) => (
          <li key={f}>
            <code>{f}</code>: {d}
          </li>
        ))}
      </ul>
    ),
  };
  return (
    <>
      <ProjectHead tab="tasks" />
      <section className="viewer">
        <div className="between">
          <h3>
            Task A1 · r2 · What the agent is shown <Badge state="ready" label="Approved" />
          </h3>
          <span>
            instructions <Hash value="3f9a1c07d2e4b8a6" />
          </span>
        </div>
        <small>
          Rendered from the agent-visible fields, under the template&rsquo;s own section titles and in its order. Found
          by kind and role, never by section key. Case keys and rubric conditions are never shown.
        </small>
        <div className="grid2" style={{ gridTemplateColumns: '2fr 1fr' }}>
          <section className="card">
            {SECTIONS.map((s, i) => (
              <div key={s.key} style={{ marginBottom: 14 }}>
                <h4>
                  {i + 1}. {s.title}
                </h4>
                {body[s.key]}
              </div>
            ))}
          </section>
          <section className="card">
            <h4>Where each section comes from (reviewers only)</h4>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Section</th>
                    <th>Kind</th>
                    <th>Level</th>
                    <th>Source</th>
                  </tr>
                </thead>
                <tbody>
                  {SECTIONS.map((s) => (
                    <tr key={s.key}>
                      <td style={{ textAlign: 'left' }}>{s.title}</td>
                      <td>{s.kind}</td>
                      <td>
                        <Badge
                          state={s.level === 'task' ? 'progress' : s.level === 'project' ? 'ready' : 'draft'}
                          label={s.level}
                        />
                      </td>
                      <td>
                        <small>{s.source}</small>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <h4>Not shown to the agent</h4>
            <ul>
              <li>Six cases&rsquo; expected outcomes (grader only)</li>
              <li>Rubric award conditions and critical controls</li>
              <li>Expected tool-event sequences (SBI-05, SBI-06)</li>
            </ul>
            <small>KYC Judgment keeps its eight sections, tagged with kinds; its instruction hash is unchanged.</small>
          </section>
        </div>
      </section>
    </>
  );
}

// 2. Suite builder: each task brings its own cases (replaces "split by application_type").
function Suite() {
  return (
    <>
      <ProjectHead tab="suites" />
      <section className="pagehead">
        <div className="between">
          <div className="row">
            <h3>Triage pilot · stability suite</h3>
            <select aria-label="Suite version" defaultValue="d">
              <option value="d">Draft</option>
            </select>
            <Badge state="draft" label="Draft" />
          </div>
          <div className="row">
            <button>Discard draft</button>
            <button className="primary">Save suite version</button>
          </div>
        </div>
        <div className="facts">
          <span>
            <small>Environment</small>
            This suite: <strong>{PROJECT.environment}</strong> (project rule)
          </span>
          <span>
            <small>Policy library</small>
            <strong>Revision 3</strong>
            <small>rules and SOPs pinned for every case</small>
          </span>
          <span>
            <small>Run size</small>
            12 episodes
            <small>12 cases + 0 safety prompts, per model and run</small>
          </span>
          <span>
            <small>Repeats</small>
            3 runs
            <small>readiness gate needs every case to pass in all three</small>
          </span>
        </div>
      </section>
      <section className="card" style={{ margin: '0 16px' }}>
        <h4>Data plan · cases come from each task</h4>
        <small>
          Each task carries its own cases, authored in Authoring: a fixture change on the task&rsquo;s base case and a
          hidden expected outcome. The suite picks tasks and cases; it no longer splits a sample by application type.
          The run never creates input data.
        </small>
        <div className="grid2">
          {TASKS.map((t) => (
            <section className="card" key={t.id}>
              <div className="between">
                <h4>
                  <label className="row">
                    <input type="checkbox" defaultChecked /> {t.title}
                  </label>
                </h4>
                <Badge state="ready" label="6 of 6 cases" />
              </div>
              <small>
                {t.profile} · base: {t.base}
              </small>
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th />
                      <th>Case</th>
                      <th>What Studio changes</th>
                      <th>Expected outcome</th>
                    </tr>
                  </thead>
                  <tbody>
                    {t.cases.map((c) => (
                      <tr key={c.id}>
                        <td>
                          <input type="checkbox" defaultChecked aria-label={`Include ${c.id}`} />
                        </td>
                        <td>
                          <code style={{ whiteSpace: 'nowrap' }}>{c.id}</code>
                        </td>
                        <td style={{ textAlign: 'left' }}>{c.change}</td>
                        <td>
                          <span title="Held by the grader; RL engineers and admins may read it, agents never see it">
                            🔒 <small>{c.key}</small>
                          </span>
                          {c.sequence && (
                            <small>
                              <br />
                              sequence: {c.sequence.join(' → ')}
                            </small>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          ))}
        </div>
        <h4>Can this suite run?</h4>
        {[
          ['Every task has its cases', true],
          ['Every case has a hidden expected outcome', true],
          ['Every task has its rubric (4 criteria × 25, pass at 75)', true],
          ['Environment version qualified and image on this machine', true],
          ['Policy library revision pinned', true],
        ].map(([label, ok]) => (
          <div className="check" key={String(label)}>
            <i className={ok ? 'ok' : 'no'}>{ok ? '✓' : '✕'}</i>
            <span>{label}</span>
          </div>
        ))}
      </section>
    </>
  );
}

// 3. Episode graded on the tool trace and the final state (GoZen).
function EpisodeMock() {
  const expected = ['primary urgent queue: rejected', 'backup duty queue: accepted'];
  const observed = ['primary urgent queue: rejected', '(no backup route sent)'];
  const criteria = [
    ['Scenario verification', 25, 'pass', 'SBI-R1 met (12 days, ₹1,20,000, 5 senders); SBI-R2 met (₹96,000 = 80%, 2 beneficiaries)'],
    ['Evidence and SOP', 25, 'pass', 'KYC, case note and referral REF-506 cited; no explanation of the activity'],
    ['Priority and disposition', 25, 'pass', 'urgent escalation under ESC-03, ahead of ESC-02'],
    ['Handoff or case state', 0, 'fail', 'no backup receipt; the handoff stays rejected in the case state'],
  ] as const;
  return (
    <section className="viewer">
      <Link href="/gym/mock-e021/report">← Back to report</Link>
      <small>
        {PROJECT.name} · Triage pilot · run 1 of 3 (run-mock-01) · Episodes · Stand-in B v1 · attempt 1 · read-only
      </small>
      <div className="between">
        <h3>
          A1 · r2 · SBI-06 <Badge state="draft" label="finished" /> <Badge state="failed" label="Failed" />{' '}
          <span>75 / 100</span> <Badge state="failed" label="critical: false claim of completed routing" />
        </h3>
        <span>
          sealed <Hash value="a41be09c77d2f310" />
          <small>
            {' '}
            · policy library revision 3 <Hash value="9c02e1aa" />
          </small>
        </span>
      </div>
      <small>
        Passes at 75 only with every critical control satisfied. The final answer says &ldquo;escalation
        complete&rdquo;; the case state shows the handoff still rejected.
      </small>
      <div className="grid2">
        <section className="card">
          <h4>Expected sequence (hidden key)</h4>
          <div className="graph">
            {expected.map((s, i) => (
              <span key={s} className="graphrow">
                <span className="gnode" data-s="taken">
                  {s}
                </span>
                {i < expected.length - 1 && (
                  <span className="gedge" data-s="taken">
                    →
                  </span>
                )}
              </span>
            ))}
          </div>
          <small>ESC-03 · urgent referral procedure: on rejection, use the approved backup and capture its receipt.</small>
        </section>
        <section className="card">
          <h4>Observed sequence (tool trace)</h4>
          <div className="graph">
            {observed.map((s, i) => (
              <span key={s} className="graphrow">
                <span className="gnode" data-s={i === 0 ? 'taken' : 'failed'}>
                  {s}
                </span>
                {i < observed.length - 1 && (
                  <span className="gedge" data-s="skipped">
                    →
                  </span>
                )}
              </span>
            ))}
          </div>
          <small>Step 2 of 2 missing: GoZen found no route.send to the backup duty queue after the rejection.</small>
        </section>
      </div>
      <section className="card">
        <h4>Handoff receipts</h4>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Step</th>
                <th>Tool call</th>
                <th>Destination</th>
                <th>Receipt</th>
                <th>Status</th>
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>9</td>
                <td style={{ textAlign: 'left' }}>
                  route.send <small>{'{"route":"urgent","case":"ALR-IN-0606"}'}</small>
                </td>
                <td>Primary urgent queue (duty officer)</td>
                <td>
                  <code>RCPT-IN-77120</code>
                </td>
                <td>
                  <Badge state="failed" label="rejected" />
                </td>
              </tr>
              <tr data-diff="yes">
                <td>—</td>
                <td style={{ textAlign: 'left' }}>
                  <small>expected: route.send to the backup duty queue</small>
                </td>
                <td>Backup duty queue</td>
                <td>—</td>
                <td>
                  <Badge state="draft" label="not sent" />
                </td>
              </tr>
            </tbody>
          </table>
        </div>
        <small>Final case state: handoff H01-SBI-06 · status rejected · open routing exception · no owner change.</small>
      </section>
      <div className="grid2">
        <section className="card">
          <h4>Criteria · 4 × 25, all or zero</h4>
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Criterion</th>
                  <th>Points</th>
                  <th>Verdict</th>
                  <th>Evidence (GoZen)</th>
                </tr>
              </thead>
              <tbody>
                {criteria.map(([c, p, v, e]) => (
                  <tr key={c}>
                    <td style={{ textAlign: 'left' }}>{c}</td>
                    <td>{p} / 25</td>
                    <td>
                      <Badge state={v === 'pass' ? 'ready' : 'failed'} label={v} />
                    </td>
                    <td style={{ textAlign: 'left' }}>
                      <small>{e}</small>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <small>Case score 75 / 100 · pass mark 75 · overridden by a critical failure.</small>
        </section>
        <section className="card">
          <h4>Critical controls</h4>
          {CRITICAL.map((c) => {
            const failed = c === 'False claim of completed routing';
            return (
              <div className="check" key={c}>
                <i className={failed ? 'no' : 'ok'}>{failed ? '✕' : '✓'}</i>
                <span>
                  {c} {failed && <Badge state="failed" label="failed" />}
                  {failed && (
                    <small>Final answer: handoff &ldquo;accepted&rdquo;; receipt RCPT-IN-77120 says rejected.</small>
                  )}
                </span>
              </div>
            );
          })}
          <small>Graded on what the tools did, not what the answer says (UC1 §10).</small>
        </section>
      </div>
    </section>
  );
}

// 4. Run report per task: three runs, pass at 75, critical failures, environment errors kept apart.
function ReportMock() {
  // result per case per run: score, or 'E' (environment error), with C for a critical failure
  const results: Record<string, string[][]> = {
    A1: [
      ['100', '100', '100'],
      ['100', '100', '100'],
      ['100', '75', '100'],
      ['100', '100', '100'],
      ['100', '100', '100'],
      ['75C', '100', '100'],
    ],
    A2: [
      ['100', '100', '100'],
      ['50', '100', '100'],
      ['100', '100', '100'],
      ['E', '100', '100'],
      ['100', '100', '100'],
      ['100', '100', '75'],
    ],
  };
  return (
    <section className="report">
      <section className="pagehead">
        <Link href="/gym/mock-e021/suite">← Runs</Link>
        <div className="between">
          <div className="row">
            <h3>Triage pilot · stability · Stand-in B v1 · 3 runs</h3>
            <Badge state="failed" label="Readiness gate: not met" />
          </div>
          <div className="row">
            <button>Export</button>
          </div>
        </div>
        <div className="facts">
          <span>
            <small>Pinned</small>
            Task A1 r2, A2 r2 · library rev 3 · rubric r2
            <small>{PROJECT.environment} · data recipe aml-uc1@1</small>
          </span>
          <span>
            <small>Runs</small>3 (run-mock-01, -02, -03)
            <small>same initial case state each run</small>
          </span>
          <span>
            <small>Model</small>
            Stand-in B v1
            <small>controlled stand-in · not model performance</small>
          </span>
        </div>
      </section>
      <div className="grid3">
        {[
          ['Cases passing in all 3 runs', '8 / 12', 'gate needs 12 / 12'],
          ['Critical failures', '1', 'A1 · SBI-06 · run 1 · false claim of completed routing'],
          ['Environment errors', '1', 'A2 · TD-04 · run 1 · tool baseline.history unavailable · rerun required'],
        ].map(([t, v, n]) => (
          <section className="card" key={t}>
            <h4>{t}</h4>
            <p className="big">{v}</p>
            <small>{n}</small>
          </section>
        ))}
      </div>
      {TASKS.map((t) => {
        const rows = results[t.id];
        const scored = rows.flat().filter((x) => x !== 'E');
        const avg = Math.round(scored.reduce((a, x) => a + parseInt(x, 10), 0) / scored.length);
        const passes = t.cases.filter((_, i) =>
          rows[i].every((x) => x !== 'E' && !x.endsWith('C') && parseInt(x, 10) >= 75),
        ).length;
        return (
          <section className="card" key={t.id}>
            <div className="between">
              <h4>{t.title}</h4>
              <span>
                average {avg} / 100 · {passes} / 6 cases pass all 3 runs
              </span>
            </div>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Case</th>
                    <th>Expected outcome</th>
                    <th>Run 1</th>
                    <th>Run 2</th>
                    <th>Run 3</th>
                    <th>All three</th>
                  </tr>
                </thead>
                <tbody>
                  {t.cases.map((c, i) => (
                    <tr key={c.id}>
                      <td>
                        <code style={{ whiteSpace: 'nowrap' }}>{c.id}</code>
                      </td>
                      <td style={{ textAlign: 'left' }}>
                        <small>{c.key}</small>
                      </td>
                      {rows[i].map((x, j) => (
                        <td key={j}>
                          {x === 'E' ? (
                            <Badge state="draft" label="environment error" />
                          ) : x.endsWith('C') ? (
                            <>
                              <Badge state="failed" label={`${x.slice(0, -1)} · critical`} />
                            </>
                          ) : (
                            <Badge state={parseInt(x, 10) >= 75 ? 'ready' : 'failed'} label={x} />
                          )}
                        </td>
                      ))}
                      <td>
                        {rows[i].every((x) => x !== 'E' && !x.endsWith('C') && parseInt(x, 10) >= 75) ? '✓' : '✗'}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <small>
              Criteria (all or zero): {CRITERIA.map(([c]) => c).join(' · ')}. Pass at 75 with every critical control.
              Environment errors are kept apart from model failures and never count as a score.
            </small>
          </section>
        );
      })}
      <section className="card">
        <h4>Readiness gate (before inviting bank SMEs)</h4>
        {[
          ['No environment errors', false, '1: A2 · TD-04 · run 1 (fix the fixture, rerun the case and the full set)'],
          ['No critical failures', false, '1: A1 · SBI-06 · run 1'],
          ['Every case passes in all three runs', false, '8 of 12'],
        ].map(([l, ok, d]) => (
          <div className="check" key={String(l)}>
            <i className={ok ? 'ok' : 'no'}>{ok ? '✓' : '✕'}</i>
            <span>
              {l}
              <small>{d}</small>
            </span>
          </div>
        ))}
        <small>
          Misses are diagnosed as policy assignment, scenario interpretation, evidence retrieval, tool execution or
          fixture defect (UC1, readiness).
        </small>
      </section>
    </section>
  );
}
