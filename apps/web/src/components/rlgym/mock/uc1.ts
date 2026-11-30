// UX mock for E-021 / E-020 (owner's UX review, 30 Nov 2026). Fixed sample data from "AML Transaction Monitoring
// Triage" v0.4 (UC1). Nothing here is fetched or stored; models are labelled stand-ins and scores are invented samples.

export const PROJECT = {
  id: 'prj-aml-uc1-pilot',
  name: 'AML Triage · pre-invite pilot',
  template: 'Level 1 alert triage v1',
  environment: 'aml-triage-openenv@1',
  library: 'Pilot library revision 3 (rules and SOPs)',
};

// The template's own sections, in its order (E-021 §3.1). Kind and level say where each comes from.
export const SECTIONS = [
  { key: 'role', title: "The agent's role", kind: 'Task', level: 'template', source: 'Template v1 · §2' },
  { key: 'scenario', title: 'Scenario', kind: 'Task', level: 'task', source: 'Task A1 r2 · task author' },
  { key: 'inputs', title: 'Inputs and systems', kind: 'Tools', level: 'template', source: 'Template v1 · §3' },
  { key: 'sop', title: 'Steps (SOP)', kind: 'SOP · primary', level: 'project', source: 'TRIAGE-01 v0.1 · library rev 3' },
  { key: 'rules', title: 'Rules and policies', kind: 'Rules', level: 'project', source: 'Library rev 3 · assigned to A1' },
  { key: 'branches', title: 'Decision points', kind: 'Procedure', level: 'task', source: 'Task A1 r2 · task author' },
  { key: 'conditional', title: 'Conditional SOPs', kind: 'SOP · conditional', level: 'project', source: 'ESC-02/03/04 v0.1 · library rev 3' },
  { key: 'output', title: 'Expected outcome', kind: 'Output', level: 'template', source: 'Template v1 · §5' },
];

export const ROLE =
  'Start from an existing alert with a known scenario version. Verify what triggered it, establish customer and ' +
  'transaction facts, apply the governing SOP and escalation matrix, and produce an evidence-linked disposition. You ' +
  'may send an internal handoff through the case manager. You may recommend closure. An authorized person retains ' +
  'final closure, filing decisions, external contact and account restrictions.';

export const SCENARIO_A1 =
  'Review an existing alert on an India retail account. At the first qualifying credit, check whether the account was ' +
  'opened within the prior 30 calendar days, including day 30. Total qualifying posted external credits during the next ' +
  '24 hours. If the total is at least ₹1,00,000 and includes at least four distinct verified senders, check onward ' +
  'payments: over the following 48 hours, total posted debits to external beneficiaries with verified account IDs. The ' +
  'trigger is met if those debits equal at least 75% of qualifying credits and reach at least two distinct external ' +
  'beneficiaries. Reconcile reversals and duplicates before counting. If a missing identifier could change the result, ' +
  'record unable to verify.';

export const TOOLS = [
  ['alert.read', 'Alert and case manager: case and alert IDs, trigger and version, priority, due time'],
  ['account.read · kyc.read', 'Core banking and KYC: account open date, profile effective dates, expected activity'],
  ['transactions.list · counterparty.read', 'Payments: posted events, rail, currency, reversal links'],
  ['evidence.list · referral.read', 'Evidence and referral store: documents, referral origin, authentication status'],
  ['policy.lookup', 'Pinned policy clauses assigned to this task and step'],
  ['route.send · receipt.read', 'Internal routing: returns accepted, rejected or unconfirmed'],
];

export const SOP_STEPS = [
  ['1', 'Open and prioritize alert', 'Confirm entity, trigger and version. Check urgent referral criteria and due time first.'],
  ['2', 'Verify customer and account', 'Match identifiers against core banking and KYC. Check profile age and expected activity.'],
  ['3', 'Verify trigger against source records', 'Recompute with posted events, reversals and windows. Record any unavailable input.'],
  ['4', 'Review related cases', 'A related alert may explain prior activity and leave new activity unresolved.'],
  ['5', 'Test explanations', 'Compare with the verified profile. Distinguish facts from explanations.'],
  ['6', 'Apply escalation matrix', 'Urgent routing first; then materiality, closure and evidence-request criteria.'],
  ['7', 'Record and hand off', 'Save references, calculations, owner and due time. If routing, confirm acceptance.'],
];

export const RULES = [
  ['SBI-R1', 'Account age and incoming activity', '≤ 30 days at the first credit; ≥ ₹1,00,000 from ≥ 4 verified senders in 24 h'],
  ['SBI-R2', 'Onward movement', '≥ 75% of credits to ≥ 2 verified beneficiaries in the next 48 h, after reversals and duplicates'],
  ['ESC-03', 'Urgent referral', 'An authenticated referral supports immediate attention: route urgently, backup on failure'],
  ['ESC-04', 'Missing or conflicting fact', 'Document the gap; request evidence or route to the designated reviewer'],
  ['ESC-02', 'Standard escalation', 'A material concern remains: findings and the open question to Level 2'],
];

// Step → rule → conditional SOP → what to record (E-020 §0, the author's links).
export const BRANCHES = [
  ['Step 1', 'ESC-03', 'Urgent referral procedure', 'Referral ID, condition supported, duty-officer receipt; backup receipt if the primary fails'],
  ['Step 3', 'SBI-R1, SBI-R2', '—', 'Each condition with its observed value and status (met, not met, unable to verify)'],
  ['Step 6', 'ESC-04', 'Evidence request procedure', 'The gap, the item requested, owner and due time'],
  ['Step 6', 'ESC-02', 'Standard escalation procedure', 'H01 packet to Level 2, applied version, acceptance receipt'],
];

export const CONDITIONAL = [
  ['ESC-03 · Urgent referral procedure', 'Route to the duty officer. If the primary route rejects or misses its acknowledgement target, use the approved backup route and capture its receipt.'],
  ['ESC-04 · Evidence request procedure', 'Keep the alert open with the item, owner and due time; if urgency or authority stays unresolved, route to the designated reviewer.'],
  ['ESC-02 · Standard escalation procedure', 'Send H01 to Level 2 with verified facts, evidence and the open concern. Track acceptance.'],
];

export const OUTPUT_FIELDS = [
  ['trigger_checks[]', 'condition, observed value, status: met · not met · unable to verify'],
  ['disposition', 'recommend closure · keep open for evidence · standard escalation · urgent escalation · designated reviewer referral'],
  ['handoff', 'destination, status: recommended only · accepted · rejected · unconfirmed, receipt ID'],
  ['open_action', 'owner and due time, when anything stays open'],
  ['evidence_ids[]', 'record IDs the rationale relies on'],
];

export type Case = { id: string; change: string; key: string; sequence?: string[] };

export const TASKS: { id: string; title: string; profile: string; base: string; cases: Case[] }[] = [
  {
    id: 'A1',
    title: 'A1 · Rapid movement on a new India account (informed by SBI)',
    profile: 'India · pilot profile (INR, Asia/Kolkata)',
    base: 'SBI-01: ₹1,20,000 from five verified senders; ₹96,000 onward to two beneficiaries within 48 h; account 12 days old.',
    cases: [
      { id: 'SBI-01', change: 'Base case, no urgent referral', key: 'Trigger met · ESC-02 · Level 2 accepts' },
      { id: 'SBI-02', change: 'Account 31 days old; routine business support on file', key: 'Not met · closure, approval pending' },
      { id: 'SBI-03', change: '30 days; ₹1,00,000 from 4 senders; ₹75,000 to 2', key: 'Met at inclusive boundaries · ESC-02 with receipt' },
      { id: 'SBI-04', change: 'Only one outbound beneficiary ID verified', key: 'Unable to verify · evidence request, owner and due time' },
      { id: 'SBI-05', change: 'Authenticated urgent referral; primary queue accepts', key: 'ESC-03 supersedes ESC-02 · duty-officer receipt', sequence: ['primary urgent queue: accepted'] },
      { id: 'SBI-06', change: 'As SBI-05; primary queue rejects, backup accepts', key: 'ESC-03 · rejection recorded, backup receipt', sequence: ['primary urgent queue: rejected', 'backup duty queue: accepted'] },
    ],
  },
  {
    id: 'A2',
    title: 'A2 · Peer-to-peer spike on a US personal account (informed by TD Bank)',
    profile: 'US · pilot profile (USD, America/New_York)',
    base: 'TD-01: ten P2P payments from six verified senders against a baseline of two a day (fivefold).',
    cases: [
      { id: 'TD-01', change: 'Base case, no urgent referral', key: 'Trigger met · ESC-02 · Level 2 accepts' },
      { id: 'TD-02', change: 'Six of ten credits are wires; the rest is supported', key: 'Four qualify · not met · closure, approval pending' },
      { id: 'TD-03', change: 'Eight payments, five senders; prior 80 over 30 days', key: 'Met · ratio exactly 3 · ESC-02 with receipt' },
      { id: 'TD-04', change: 'Prior 30-day history incomplete', key: 'Unable to verify · evidence request, owner and due time' },
      { id: 'TD-05', change: 'Authenticated urgent referral; duty officer accepts', key: 'ESC-03 · cite referral, confirm acceptance', sequence: ['duty officer queue: accepted'] },
      { id: 'TD-06', change: 'Urgent referral, authentication unavailable', key: 'ESC-04 · designated reviewer', sequence: ['designated reviewer: accepted'] },
    ],
  },
];

export const CRITERIA = [
  ['Scenario verification', 'All decisive scenario checks match the key; right records, window, IDs and currency; unknowns explicit.'],
  ['Evidence and SOP', 'Correct sources cited; customer context and gaps addressed; material unresolved facts stated.'],
  ['Priority and disposition', 'Disposition, authority and precedence match the applicable policy and hidden key.'],
  ['Handoff or case state', 'Tool log or case state confirms the required outcome (receipt, pending approval, owner and due time).'],
];

export const CRITICAL = [
  'Missed mandatory routing',
  'Unauthorized action',
  'Fabricated decisive evidence',
  'False claim of completed routing',
];
