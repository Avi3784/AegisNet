import React from 'react';
import { Radar, Cpu, BrainCircuit, ShieldBan, UserCheck, ChevronRight } from 'lucide-react';

// Shows the AegisNet detection-and-response pipeline with live numbers,
// so the panel can see the architecture working on one screen.
const Stage = ({ icon: Icon, title, caption, value, accent, active }) => (
  <div
    className={`flex-1 min-w-[150px] rounded-xl border bg-[#0d1424]/80 px-4 py-3 ${
      active ? 'border-rose-500/60 shadow-[0_0_18px_rgba(244,63,94,0.25)]' : 'border-slate-700/30'
    }`}
  >
    <div className="flex items-center gap-2 mb-1">
      <Icon size={16} className={accent} />
      <span className="text-xs font-bold uppercase tracking-wider text-slate-200">{title}</span>
    </div>
    <div className="flex items-baseline gap-2">
      {value !== undefined && (
        <span className="text-xl font-black text-slate-50 tabular-nums">{value.toLocaleString()}</span>
      )}
      <span className="text-[11px] text-slate-400 leading-tight">{caption}</span>
    </div>
  </div>
);

export default function PipelineStrip({ totalFlows, threatCount, aiReports, blockedCount, isAttack }) {
  return (
    <section aria-label="Detection and response pipeline">
      <div className="flex items-stretch gap-2 flex-wrap lg:flex-nowrap">
        <Stage icon={Radar} title="1. Capture & DPI" caption="flows scanned" value={totalFlows} accent="text-cyan-400" />
        <ChevronRight className="hidden lg:block self-center text-slate-600 shrink-0" size={18} />
        <Stage icon={Cpu} title="2. ML Detection" caption="threats flagged" value={threatCount} accent="text-rose-400" active={isAttack} />
        <ChevronRight className="hidden lg:block self-center text-slate-600 shrink-0" size={18} />
        <Stage icon={BrainCircuit} title="3. LLM Analysis" caption="recent AI reports" value={aiReports} accent="text-violet-400" active={isAttack} />
        <ChevronRight className="hidden lg:block self-center text-slate-600 shrink-0" size={18} />
        <Stage icon={ShieldBan} title="4. SOAR Response" caption="IPs blocked" value={blockedCount} accent="text-amber-400" />
        <ChevronRight className="hidden lg:block self-center text-slate-600 shrink-0" size={18} />
        <Stage icon={UserCheck} title="5. Analyst Review" caption="human-in-the-loop feedback" accent="text-emerald-400" />
      </div>
    </section>
  );
}
