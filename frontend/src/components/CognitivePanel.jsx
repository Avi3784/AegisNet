import React, { useState, useEffect } from 'react';
import { motion } from 'framer-motion';
import { BrainCircuit, CheckCircle2, ShieldAlert, Copy, Check, MessageSquareText, ThumbsUp, ThumbsDown, AlertCircle } from 'lucide-react';
import ChatbotModal from './ChatbotModal';
import MitreMatrix from './MitreMatrix';
import { API_URL } from '../config';

const CognitivePanel = ({ latestThreat, token }) => {
  const [copied, setCopied] = useState(false);
  const [isChatOpen, setIsChatOpen] = useState(false);
  const [feedbackState, setFeedbackState] = useState(null); // null | 'submitting' | 'thankyou' | 'error'

  const report = latestThreat?.cognitive_report;
  // The LLM can return a partial report, so never assume these fields exist
  const mitigation = Array.isArray(report?.Recommended_Mitigation)
    ? report.Recommended_Mitigation
    : report?.Recommended_Mitigation
    ? [String(report.Recommended_Mitigation)]
    : [];
  const analysisText = report?.Threat_Analysis || '';

  // New threat arrived: reset the analyst verdict buttons
  useEffect(() => {
    setFeedbackState(null);
  }, [latestThreat?.timestamp]);

  const handleFeedback = async (isTruePositive) => {
    if (!latestThreat?.timestamp) return;
    setFeedbackState('submitting');
    try {
      const res = await fetch(`${API_URL}/api/feedback`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json',
          'Authorization': `Bearer ${token}`
        },
        body: JSON.stringify({
          threat_id: latestThreat.timestamp,
          is_true_positive: isTruePositive,
          features: latestThreat?.features || {}
        })
      });
      // Only say "thank you" if the server really accepted the verdict
      setFeedbackState(res.ok ? 'thankyou' : 'error');
    } catch (e) {
      console.error('Failed to send feedback', e);
      setFeedbackState('error');
    }
    setTimeout(() => setFeedbackState(null), 4000);
  };

  const handleCopy = () => {
    if (!report) return;
    const text = `THREAT REPORT: ${latestThreat.attack_type}\n\nANALYSIS: ${analysisText}\n\nCONFIDENCE: ${report.Confidence_Validation || 'n/a'}\n\nMITIGATION:\n- ${mitigation.join('\n- ')}`;
    navigator.clipboard?.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  return (
    <div className="bg-[#0d1424]/80 backdrop-blur-xl border border-slate-700/30 rounded-2xl p-4 flex flex-col h-[400px]">
      <div className="flex items-center justify-between mb-4 pb-3 border-b border-slate-700/30 flex-wrap gap-2">
        <div>
          <h3 className="text-lg font-bold text-slate-100 flex items-center gap-2">
            <BrainCircuit className="text-violet-400" size={20} />
            Cognitive AI Analysis
          </h3>
          <p className="text-[11px] text-slate-500 mt-0.5">LLM explanation. The analyst verdict is stored for model retraining.</p>
        </div>
        <div className="flex items-center gap-2 flex-wrap">
          <button 
                        onClick={() => setIsChatOpen(true)}
            disabled={!report}
            className="text-xs bg-violet-600/30 hover:bg-violet-500/40 text-violet-100 px-3 py-1.5 rounded-lg flex items-center gap-1.5 transition-colors disabled:opacity-40 border border-violet-500/20 font-medium"
          >
            <MessageSquareText size={14} />
            Ask Copilot
          </button>

          {feedbackState === 'thankyou' ? (
            <motion.div
              initial={{ scale: 0.8, opacity: 0 }}
              animate={{ scale: 1, opacity: 1 }}
              className="text-xs bg-emerald-500/20 text-emerald-300 px-3 py-1.5 rounded-lg border border-emerald-500/30 font-bold flex items-center gap-1.5"
            >
              <CheckCircle2 size={14} className="text-emerald-400" />
              Verdict saved
            </motion.div>
          ) : feedbackState === 'error' ? (
            <div className="text-xs bg-rose-500/15 text-rose-300 px-3 py-1.5 rounded-lg border border-rose-500/30 font-bold flex items-center gap-1.5">
              <AlertCircle size={14} />
              Could not save, try again
            </div>
          ) : (
            <>
              <button
                                onClick={() => handleFeedback(true)}
                disabled={!report || feedbackState === 'submitting'}
                className="text-xs bg-emerald-500/15 hover:bg-emerald-500/25 text-emerald-300 px-3 py-1.5 rounded-lg flex items-center gap-1.5 transition-colors disabled:opacity-40 border border-emerald-500/30 font-medium"
              >
                <ThumbsUp size={13} className="text-emerald-400" />
                Confirm Threat
              </button>
              <button
                                onClick={() => handleFeedback(false)}
                disabled={!report || feedbackState === 'submitting'}
                className="text-xs bg-rose-500/15 hover:bg-rose-500/25 text-rose-300 px-3 py-1.5 rounded-lg flex items-center gap-1.5 transition-colors disabled:opacity-40 border border-rose-500/30 font-medium"
              >
                <ThumbsDown size={13} className="text-rose-400" />
                False Positive
              </button>
            </>
          )}

          <button 
            onClick={handleCopy}
            disabled={!report}
            className="text-xs bg-slate-800/80 hover:bg-slate-700 text-slate-300 px-2.5 py-1.5 rounded-lg flex items-center gap-1 transition-colors disabled:opacity-40 border border-slate-700/30"
          >
            {copied ? <Check size={14} className="text-emerald-400" /> : <Copy size={14} />}
            {copied ? 'Copied' : 'Copy'}
          </button>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto pr-2 custom-scrollbar">
        {!report ? (
          <div className="h-full flex items-center justify-center text-slate-500 text-sm flex-col gap-3">
            <BrainCircuit size={48} className="text-slate-700" />
            <p>No active threat. The Cognitive Engine runs when the ML model flags an attack.</p>
          </div>
        ) : (
          <motion.div 
            key={latestThreat.timestamp}
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            className="space-y-4"
          >
            <div>
              <h4 className="text-xs font-bold text-slate-400 uppercase tracking-widest mb-1">Detected Attack</h4>
              <p className="text-rose-400 font-bold text-base">{latestThreat.attack_type}</p>
            </div>
            
            <div>
              <h4 className="text-xs font-bold text-slate-400 uppercase tracking-widest mb-1 flex items-center gap-1">
                <ShieldAlert size={14} className="text-amber-400" /> Threat Analysis
              </h4>
              <p className="text-slate-300 text-sm leading-relaxed border-l-2 border-violet-500/40 pl-3 py-1">
                {(analysisText || 'Analysis pending...').split('[OSINT: APT DETECTED]').map((part, i, arr) => (
                  <React.Fragment key={i}>
                    {part}
                    {i < arr.length - 1 && (
                      <span className="text-rose-500 font-bold bg-rose-950/40 px-1 rounded mx-1">
                        [OSINT: APT DETECTED]
                      </span>
                    )}
                  </React.Fragment>
                ))}
              </p>
            </div>

            <div>
              <h4 className="text-xs font-bold text-slate-400 uppercase tracking-widest mb-1 flex items-center gap-1">
                <CheckCircle2 size={14} className="text-emerald-400" /> Confidence
              </h4>
              <p className="text-emerald-300 text-sm bg-emerald-900/20 inline-block px-3 py-1 rounded-lg border border-emerald-500/20">
                {report.Confidence_Validation || 'Not provided'}
              </p>
            </div>

            <div>
              <h4 className="text-xs font-bold text-slate-400 uppercase tracking-widest mb-2">Recommended Mitigation</h4>
              <ul className="space-y-2">
                {mitigation.map((step, i) => (
                  <motion.li 
                    initial={{ opacity: 0, x: 10 }}
                    animate={{ opacity: 1, x: 0 }}
                    transition={{ delay: i * 0.15 }}
                    key={i} 
                    className="text-sm text-slate-300 flex items-start gap-2 bg-slate-800/60 p-2.5 rounded-lg border border-slate-700/30"
                  >
                    <span className="text-violet-400 font-bold mt-0.5 text-xs">{i + 1}.</span>
                    <span>{step}</span>
                  </motion.li>
                ))}
              </ul>
            </div>
            
            <MitreMatrix activeTechniques={report.MITRE_Techniques || []} />
          </motion.div>
        )}
      </div>
      
      {report && (
        <ChatbotModal 
          isOpen={isChatOpen} 
          onClose={() => setIsChatOpen(false)} 
          token={token}
          initialContext={{
            attack_type: latestThreat.attack_type,
            analysis: analysisText,
            mitigation: mitigation.join(', ')
          }} 
        />
      )}
    </div>
  );
};

export default CognitivePanel;
