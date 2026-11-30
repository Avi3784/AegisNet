import React, { useState, useMemo } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import { AlertTriangle, Clock, MessageSquareText, Download } from 'lucide-react';
import ChatbotModal from './ChatbotModal';
import { API_URL } from '../config';

const ThreatTimeline = ({ threats, token }) => {
  const [selectedThreat, setSelectedThreat] = useState(null);

  // Group consecutive identical attacks to reduce clutter. Newest group is shown first.
  // Each group keeps a stable id (its first timestamp) so cards no longer disappear
  // when a repeated attack is added to an existing group.
  const groupedThreats = useMemo(() => {
    const groups = [];
    for (const current of threats) {
      const last = groups[groups.length - 1];
      if (last && last.attack_type === current.attack_type) {
        last.count += 1;
        last.timestamp = current.timestamp;
        last.cognitive_report = current.cognitive_report || last.cognitive_report;
      } else {
        groups.push({ ...current, id: current.timestamp, count: 1 });
      }
    }
    return groups.reverse();
  }, [threats]);

  const mitigationText = (report) => {
    const m = report?.Recommended_Mitigation;
    if (Array.isArray(m)) return m.join(', ');
    return m || 'No mitigation available';
  };

  return (
    <div className="bg-[#0d1424]/80 backdrop-blur-xl border border-slate-700/30 rounded-2xl p-4 flex flex-col h-[400px]">
      <div className="flex items-center justify-between mb-4 pb-3 border-b border-slate-700/30">
        <h3 className="text-lg font-bold text-slate-100 flex items-center gap-2">
          <AlertTriangle className="text-amber-400" size={20} />
          Threat Timeline
        </h3>
        <span className="flex items-center gap-2 text-xs bg-rose-500/10 text-rose-400 px-2.5 py-1 rounded-full border border-rose-500/20 font-semibold">
          <span className="w-1.5 h-1.5 rounded-full bg-rose-500 animate-pulse" />
          Live Feed
        </span>
      </div>

      <div className="flex-1 overflow-y-auto pr-2 space-y-3 custom-scrollbar">
        {groupedThreats.length === 0 && (
          <div className="h-full flex items-center justify-center text-slate-500 text-sm">
            No threats detected yet.
          </div>
        )}
        <AnimatePresence initial={false}>
          {groupedThreats.map((threat) => (
            <motion.div
              key={threat.id}
              layout
              initial={{ opacity: 0, x: -24 }}
              animate={{ opacity: 1, x: 0 }}
              transition={{ duration: 0.25 }}
              className="bg-slate-800/40 border-l-4 border-rose-500 rounded-r-xl p-3 flex flex-col gap-2 hover:bg-slate-800/60"
            >
              <div className="flex justify-between items-start">
                <div className="flex items-center gap-2">
                  <span className="font-bold text-rose-400 text-sm">{threat.attack_type}</span>
                  {threat.count > 1 && (
                    <span className="bg-rose-500/15 text-rose-400 text-[10px] px-1.5 py-0.5 rounded-full font-bold border border-rose-500/20">
                      {threat.count}x
                    </span>
                  )}
                </div>
                <span className="text-xs text-slate-500 flex items-center gap-1">
                  <Clock size={12} />
                  {new Date(threat.timestamp).toLocaleTimeString()}
                </span>
              </div>
              <p className="text-xs text-slate-400 line-clamp-2">
                {threat.cognitive_report?.Threat_Analysis || 'Analysis pending...'}
              </p>
              <div className="flex items-center gap-2 flex-wrap">
                <button
                  onClick={() => setSelectedThreat(threat)}
                  className="text-xs text-cyan-300 hover:text-cyan-200 flex items-center gap-1 bg-cyan-900/20 px-2.5 py-1 rounded-lg border border-cyan-500/15"
                >
                  <MessageSquareText size={12} />
                  Ask Copilot
                </button>
                <button
                  onClick={() => window.open(`${API_URL}/api/pcap/${threat.timestamp}`, '_blank')}
                  title="Demo export: the evidence file is simulated"
                  className="text-xs text-violet-300 hover:text-violet-200 flex items-center gap-1 bg-violet-900/20 px-2.5 py-1 rounded-lg border border-violet-500/15"
                >
                  <Download size={12} />
                  Export Evidence (demo)
                </button>
              </div>
            </motion.div>
          ))}
        </AnimatePresence>
      </div>

      <ChatbotModal
        isOpen={selectedThreat !== null}
        onClose={() => setSelectedThreat(null)}
        initialContext={
          selectedThreat
            ? {
                attack_type: selectedThreat.attack_type,
                analysis: selectedThreat.cognitive_report?.Threat_Analysis || 'No analysis available',
                mitigation: mitigationText(selectedThreat.cognitive_report),
              }
            : {}
        }
        token={token}
      />
    </div>
  );
};

export default ThreatTimeline;
