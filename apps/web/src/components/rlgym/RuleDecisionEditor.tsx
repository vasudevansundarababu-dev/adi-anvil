'use client';

import { DecisionGraph, JdmConfigProvider, type DecisionGraphType } from '@gorules/jdm-editor';
import '@gorules/jdm-editor/dist/style.css';

export function RuleDecisionEditor({ value, onChange }: {
  value: DecisionGraphType;
  onChange: (graph: DecisionGraphType) => void;
}) {
  return (
    <div style={{ height: 540 }}>
      <JdmConfigProvider>
        <DecisionGraph value={value} onChange={onChange} onReactFlowInit={(graph) => void graph.fitView()} />
      </JdmConfigProvider>
    </div>
  );
}
