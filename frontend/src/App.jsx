import React, { useState, useEffect, useRef, useMemo } from 'react';
import { ShieldAlert, Server, FileText, BarChart2, LayoutDashboard, LogOut, Zap, Settings as SettingsIcon, HelpCircle, WifiOff } from 'lucide-react';
import { AreaChart, Area, XAxis, YAxis, CartesianGrid, Tooltip, ResponsiveContainer } from 'recharts';
import { motion, AnimatePresence } from 'framer-motion';

import StatsOverview from './components/StatsOverview';
import MapWidget from './components/MapWidget';
import ThreatTimeline from './components/ThreatTimeline';
import CognitivePanel from './components/CognitivePanel';
import BlocklistTable from './components/BlocklistTable';
import AuthPage from './Auth';
import Analytics from './Analytics';
import Settings from './Settings';
import Endpoints from './Endpoints';
import Mascot from './components/Mascot';
import ChatbotModal from './components/ChatbotModal';
import HelpModal from './components/HelpModal';
import DefconBanner from './components/DefconBanner';
import PipelineStrip from './components/PipelineStrip';
import { API_URL, WS_URL } from './config';

const TABS = [
  { id: 'dashboard', label: 'Dashboard', icon: LayoutDashboard },
  { id: 'analytics', label: 'Analytics', icon: BarChart2 },
  { id: 'endpoints', label: 'Endpoints', icon: Server },
  { id: 'settings', label: 'Settings', icon: SettingsIcon },
];

export default function App() {
  const [token, setToken] = useState(localStorage.getItem('token') || null);
  const [role, setRole] = useState(localStorage.getItem('role') || null);
  const [activeTab, setActiveTab] = useState('dashboard');
  const [flows, setFlows] = useState([]);
  const [threats, setThreats] = useState([]);
  const [blockedIPs, setBlockedIPs] = useState([]);
  const [isChatOpen, setIsChatOpen] = useState(false);
  const [isHelpOpen, setIsHelpOpen] = useState(false);
  const [endpoints, setEndpoints] = useState([
    { id: 'ATM-01', ip: '192.168.1.101', status: 'HEALTHY', events: [] },
    { id: 'ATM-02', ip: '192.168.1.102', status: 'HEALTHY', events: [] },
    { id: 'ATM-03', ip: '192.168.1.103', status: 'HEALTHY', events: [] },
    { id: 'ATM-04', ip: '192.168.1.104', status: 'HEALTHY', events: [] },
    { id: 'ATM-99-HONEYPOT', ip: '192.168.1.109', status: 'HEALTHY', events: [] },
  ]);
  const [status, setStatus] = useState('connecting');
  const [stats, setStats] = useState({ totalFlows: 0, threatCount: 0 });
  const wsRef = useRef(null);

  useEffect(() => {
    if (!token) return;
    fetch(`${API_URL}/api/history`, {
      headers: { 'Authorization': `Bearer ${token}` }
    })
      .then(res => {
        if (res.status === 401) {
          // Expired/invalid token: clear it everywhere or a reload would log straight back into a dead session
          localStorage.removeItem('token');
          localStorage.removeItem('role');
          setToken(null);
          setRole(null);
          throw new Error('Unauthorized');
        }
        return res.json();
      })
      .then(data => {
        if (data.flows) {
          setFlows(data.flows);
          setStats(s => ({ ...s, totalFlows: data.flows.length }));
        }
        if (data.threats) {
          setThreats(data.threats);
          setStats(s => ({ ...s, threatCount: data.threats.length }));
        }
        if (data.blocklist) {
          setBlockedIPs(data.blocklist);
        }
      })
      .catch(err => console.error("Failed to fetch history", err));
  }, [token]);

  useEffect(() => {
    if (!token) return;
    let closedByUs = false;
    let reconnectTimer = null;

    const connectWebSocket = () => {
      // The backend requires the JWT as a query parameter (browsers can't set WS headers)
      const ws = new WebSocket(`${WS_URL}?token=${encodeURIComponent(token)}`);
      wsRef.current = ws;
      
      ws.onopen = () => setStatus('connected');
      
      ws.onmessage = (event) => {
        try {
          const data = JSON.parse(event.data);
          if (data.type === 'flow') {
            setFlows((prev) => {
              const updated = [...prev, data];
              return updated.length > 50 ? updated.slice(updated.length - 50) : updated;
            });
            setStats(s => ({ ...s, totalFlows: s.totalFlows + 1 }));
          } else if (data.type === 'threat') {
            setThreats(prev => [...prev.slice(-49), data]);
            setStats(s => ({ ...s, threatCount: s.threatCount + 1 }));
          } else if (data.type === 'block') {
            setBlockedIPs((prev) => {
              if (prev.some(b => b.ip === data.ip)) return prev;
              const updated = [...prev, data];
              return updated.length > 100 ? updated.slice(updated.length - 100) : updated;
            });
            // blockedCount is derived from blockedIPs.length at render time (no separate counter to drift)
          } else if (data.type === 'endpoint_event') {
            setEndpoints((prev) => 
              prev.map(ep => {
                if (ep.id === data.endpointId || (!data.endpointId && ep.id === 'ATM-01')) {
                  return {
                    ...ep,
                    // cap history so a long-running session doesn't grow memory without bound
                    events: [...ep.events, data.command].slice(-50)
                  };
                }
                return ep;
              })
            );
          } else if (data.type === 'playbook_action' && (data.action === 'isolate_host' || data.action === 'reconnect_host')) {
            const newStatus = data.action === 'isolate_host' ? 'ISOLATED' : 'HEALTHY';
            setEndpoints((prev) => 
              prev.map(ep => {
                if (ep.id === data.endpointId || (!data.endpointId && ep.id === 'ATM-01')) {
                  return { ...ep, status: newStatus };
                }
                return ep;
              })
            );
          }
        } catch (e) {
          console.error("Failed to parse websocket message", e);
        }
      };
      
      ws.onclose = () => {
        setStatus('disconnected');
        // Don't reconnect after logout/unmount (the cleanup below closes the socket on purpose)
        if (!closedByUs) reconnectTimer = setTimeout(connectWebSocket, 5000);
      };
    };
    
    connectWebSocket();
    
    return () => {
      closedByUs = true;
      clearTimeout(reconnectTimer);
      if (wsRef.current) wsRef.current.close();
    };
  }, [token]);

  const handleDownloadReport = async () => {
    try {
      const res = await fetch(`${API_URL}/api/reports/download`, {
        headers: { 'Authorization': `Bearer ${token}` }
      });
      if (!res.ok) throw new Error('Failed to download report');
      const blob = await res.blob();
      const url = window.URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = 'AegisNet_Executive_Report.pdf';
      a.click();
      window.URL.revokeObjectURL(url); // free memory
    } catch (e) { alert(e.message); }
  };

  // Hooks must run before the early return below
  const chatContext = useMemo(() => ({
    threats: threats.slice(-5),
    endpoints,
  }), [threats, endpoints]);

  // Threat intensity series for the chart. Computed once per flow update (and deterministic),
  // so the line no longer jumps randomly every time the page re-renders.
  const chartData = useMemo(() => {
    let level = 0;
    return flows.map((f, i) => {
      const isThreat = Number(f.flow?.prediction) === 1;
      if (isThreat) {
        level = 100;
      } else {
        level = level * 0.85;
        if (level < 5) level = 3 + ((i * 7) % 5); // small steady baseline
      }
      return { time: i, intensity: Number(level.toFixed(1)) };
    });
  }, [flows]);

  if (!token) {
    return <AuthPage onLogin={(t, r) => { 
      setToken(t); 
      setRole(r); 
      localStorage.setItem('token', t);
      localStorage.setItem('role', r);
    }} />;
  }

  const latestThreat = threats.length > 0 ? threats[threats.length - 1] : null;
  const isAttack = flows.length > 0 && Number(flows[flows.length - 1].flow?.prediction) === 1;
  const now = Date.now();
  const hasApt = latestThreat && JSON.stringify(latestThreat).includes('APT') && (now - latestThreat.timestamp < 15000);

  return (
    <div className="min-h-screen bg-[#060a13] text-slate-200 font-sans overflow-x-hidden relative">
      <DefconBanner hasApt={hasApt} isAttack={isAttack} />
      <Mascot isUnderAttack={isAttack} hasApt={hasApt} onOpenChat={() => setIsChatOpen(true)} />
      <ChatbotModal 
        isOpen={isChatOpen} 
        onClose={() => setIsChatOpen(false)} 
        token={token}
        initialContext={chatContext}
      />
      <HelpModal 
        isOpen={isHelpOpen} 
        onClose={() => setIsHelpOpen(false)} 
        activeTab={activeTab} 
      />
      {/* Static soft glows (cheap to render; the old animated grid + blobs were heavy) */}
      <div className="fixed top-[-15%] left-[-5%] w-[45%] h-[45%] bg-violet-600/15 blur-[140px] rounded-full pointer-events-none z-0" />
      <div className="fixed bottom-[-15%] right-[-5%] w-[45%] h-[45%] bg-cyan-500/10 blur-[140px] rounded-full pointer-events-none z-0" />

      <div className="max-w-[1600px] mx-auto p-6 relative z-10 space-y-6">
        
        {/* Header */}
        <header className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 border-b border-slate-800/60 pb-4">
          <div className="flex items-center gap-4">
            <div className="p-3 bg-violet-500/15 rounded-xl border border-violet-500/30">
              <ShieldAlert className="w-8 h-8 text-violet-400" />
            </div>
            <div>
              <h1 className="text-3xl font-black text-slate-50 tracking-tight">AegisNet</h1>
              <p className="text-slate-400 text-xs font-medium tracking-wider uppercase">
                Extended Detection &amp; Response for ATM Networks
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3">
            {/* Connection status */}
            <div
              className="flex items-center gap-2 text-xs px-3 py-1.5 rounded-full border border-slate-700/40 bg-slate-900/60"
              role="status"
              aria-live="polite"
            >
              <span
                className={`w-2 h-2 rounded-full ${
                  status === 'connected'
                    ? 'bg-emerald-400 shadow-[0_0_6px_rgba(52,211,153,0.7)]'
                    : status === 'connecting'
                    ? 'bg-amber-400 animate-pulse'
                    : 'bg-red-400 animate-pulse'
                }`}
              />
              <span className="text-slate-300">
                {status === 'connected' ? 'Live' : status === 'connecting' ? 'Connecting...' : 'Reconnecting...'}
              </span>
            </div>

            {/* Tabs */}
            <nav className="flex bg-[#0d1424]/80 rounded-xl p-1 border border-slate-700/30" aria-label="Main navigation">
              {TABS.map(({ id, label, icon: Icon }) => (
                <button
                  key={id}
                  onClick={() => setActiveTab(id)}
                  aria-current={activeTab === id ? 'page' : undefined}
                  className={`flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-semibold ${
                    activeTab === id
                      ? 'bg-violet-600 text-white shadow-lg shadow-violet-900/40'
                      : 'text-slate-400 hover:text-slate-100 hover:bg-slate-800/60'
                  }`}
                >
                  <Icon size={16} /> {label}
                </button>
              ))}
            </nav>

            {role === 'admin' && (
              <button
                onClick={handleDownloadReport}
                className="flex items-center gap-2 bg-[#0d1424]/80 hover:bg-slate-800 border border-emerald-500/30 text-emerald-300 px-4 py-2 rounded-xl text-sm font-semibold"
              >
                <FileText size={16} className="text-emerald-400" />
                Audit PDF
              </button>
            )}

            <button
              onClick={() => setIsHelpOpen(true)}
              className="flex items-center gap-2 bg-blue-900/30 hover:bg-blue-800/40 border border-blue-500/30 text-blue-300 px-4 py-2 rounded-xl text-sm font-semibold"
            >
              <HelpCircle size={16} /> Help
            </button>

            <button
              onClick={() => {
                setToken(null);
                setRole(null);
                localStorage.removeItem('token');
                localStorage.removeItem('role');
              }}
              title="Sign out"
              aria-label="Sign out"
              className="flex items-center gap-2 bg-rose-950/30 hover:bg-rose-900/40 border border-rose-500/20 text-rose-400 px-3 py-2 rounded-xl text-sm font-semibold"
            >
              <LogOut size={16} />
            </button>
          </div>
        </header>

        {status === 'disconnected' && (
          <div role="alert" className="flex items-center gap-3 rounded-xl border border-amber-500/30 bg-amber-950/30 px-4 py-3 text-sm text-amber-200">
            <WifiOff size={18} className="text-amber-400 shrink-0" />
            <span>
              Live feed disconnected. Make sure the backend is running (port 8000). Retrying every 5 seconds.
            </span>
          </div>
        )}

        <AnimatePresence mode="wait">
          {activeTab === 'dashboard' ? (
            <motion.div 
              key="dashboard"
              initial={{ opacity: 0, y: 20 }}
              animate={{ opacity: 1, y: 0 }}
              exit={{ opacity: 0, y: -20 }}
              transition={{ duration: 0.3 }}
              className="space-y-6"
            >
              <PipelineStrip
                totalFlows={stats.totalFlows}
                threatCount={stats.threatCount}
                aiReports={threats.filter(t => t.cognitive_report).length}
                blockedCount={blockedIPs.length}
                isAttack={isAttack}
              />

              <StatsOverview 
                totalFlows={stats.totalFlows} 
                threatCount={stats.threatCount} 
                blockedCount={blockedIPs.length} 
              />

              <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
                {/* Left Column */}
                <div className="lg:col-span-7 flex flex-col gap-6">
                  <MapWidget threats={threats} />

                  <div className="bg-[#0d1424]/80 backdrop-blur-xl glow-border rounded-2xl p-4 h-[250px] flex flex-col">
                    <div className="flex items-center justify-between mb-2">
                      <h3 className="text-sm font-bold text-slate-100 flex items-center gap-2">
                        <Zap className="text-amber-400" size={16} />
                        Live Threat Index
                      </h3>
                      <span className={`text-xs px-2 py-0.5 rounded-full font-bold ${isAttack ? 'bg-rose-500/20 text-rose-400 border border-rose-500/30' : 'bg-emerald-500/15 text-emerald-400 border border-emerald-500/30'}`}>
                        {isAttack ? 'THREAT ACTIVE' : 'ALL CLEAR'}
                      </span>
                    </div>
                    <div className="flex-1 w-full mt-4">
                      <ResponsiveContainer width="100%" height="100%">
                        <AreaChart data={chartData} margin={{ top: 10, right: 0, left: -20, bottom: 0 }}>
                          <defs>
                            <linearGradient id="colorIntensity" x1="0" y1="0" x2="0" y2="1">
                              <stop offset="5%" stopColor={isAttack ? "#ef4444" : "#8b5cf6"} stopOpacity={0.8}/>
                              <stop offset="95%" stopColor={isAttack ? "#ef4444" : "#8b5cf6"} stopOpacity={0}/>
                            </linearGradient>
                          </defs>
                          <CartesianGrid strokeDasharray="3 3" stroke="#1e293b" vertical={false} />
                          <XAxis dataKey="time" hide />
                          <YAxis 
                            domain={[0, 100]} 
                            stroke="#475569" 
                            tick={{fill: '#94a3b8', fontSize: 10}} 
                            width={50} 
                            tickFormatter={(v) => `${v}%`}
                          />
                          <Tooltip 
                            contentStyle={{backgroundColor: '#0f172a', border: '1px solid #334155', borderRadius: '8px'}} 
                            itemStyle={{color: '#e2e8f0', fontWeight: 'bold'}} 
                            labelStyle={{display: 'none'}}
                            formatter={(v) => [`${v}%`, 'Threat intensity']}
                          />
                          <Area 
                            type="monotone" 
                            dataKey="intensity" 
                            stroke={isAttack ? "#ef4444" : "#a855f7"} 
                            strokeWidth={3} 
                            fillOpacity={1} 
                            fill="url(#colorIntensity)" 
                            isAnimationActive={true}
                            animationDuration={300}
                          />
                        </AreaChart>
                      </ResponsiveContainer>
                    </div>
                  </div>

                  <div className="bg-[#0d1424]/80 backdrop-blur-xl glow-border rounded-2xl p-4 flex flex-col flex-1 min-h-[250px]">
                    <h3 className="text-sm font-bold text-slate-100 mb-3 flex items-center gap-2">
                      <Server className="text-cyan-400" size={16} />
                      Raw Flow Stream
                    </h3>
                    <div className="overflow-x-auto flex-1 custom-scrollbar">
                      <table className="w-full text-xs text-left whitespace-nowrap">
                        <thead className="uppercase text-slate-500 sticky top-0 bg-[#0a0f1a] pb-2 z-10">
                          <tr>
                            <th className="px-2 py-2">Time</th>
                            <th className="px-2 py-2">Source</th>
                            <th className="px-2 py-2">Destination</th>
                            <th className="px-2 py-2">Verdict</th>
                          </tr>
                        </thead>
                        <tbody>
                          {flows.length === 0 && (
                            <tr>
                              <td colSpan={4} className="px-2 py-8 text-center text-slate-500">
                                Waiting for network traffic...
                              </td>
                            </tr>
                          )}
                          {[...flows].reverse().slice(0, 10).map((f, i) => {
                            const isAptDetected = f.flow?.src_ip?.includes('[OSINT: APT DETECTED]') || f.flow?.dst_ip?.includes('[OSINT: APT DETECTED]') || (f.flow?.tags && f.flow.tags.some(t => t.includes('APT DETECTED')));
                            const renderAptTag = (text) => {
                              if (!text) return text;
                              if (typeof text === 'string' && text.includes('[OSINT: APT DETECTED]')) {
                                return (
                                  <span>
                                    {text.replace('[OSINT: APT DETECTED]', '')}
                                    <span className="ml-1 px-1.5 py-0.5 bg-rose-600 text-white rounded text-[9px] font-black uppercase tracking-wider animate-pulse">
                                      [OSINT: APT DETECTED]
                                    </span>
                                  </span>
                                );
                              }
                              return text;
                            };
                            return (
                              <motion.tr 
                                key={f.timestamp + "-" + i} 
                                whileHover={{ backgroundColor: 'rgba(139,92,246,0.08)' }}
                                transition={{ type: "spring", stiffness: 300 }}
                                className={`border-b border-slate-800/50 transition-colors ${isAptDetected ? 'bg-rose-950/20' : ''}`}
                              >
                                <td className="px-2 py-2 font-mono text-slate-500">
                                  {new Date(f.timestamp).toLocaleTimeString()}
                                </td>
                                <td className="px-2 py-2 text-slate-300">{renderAptTag(f.flow?.src_ip)}:{f.flow?.src_port}</td>
                                <td className="px-2 py-2 text-slate-400">{renderAptTag(f.flow?.dst_ip)}:{f.flow?.dst_port}</td>
                                <td className="px-2 py-2">
                                  {Number(f.flow?.prediction) === 1 ? 
                                    <span className="px-2 py-0.5 bg-rose-500/15 text-rose-400 rounded font-bold border border-rose-500/30 text-[11px]">ATTACK</span> :
                                    <span className="px-2 py-0.5 bg-emerald-500/10 text-emerald-400 rounded border border-emerald-500/20 text-[11px]">NORMAL</span>
                                  }
                                </td>
                              </motion.tr>
                            );
                          })}
                        </tbody>
                      </table>
                    </div>
                  </div>
                </div>

                {/* Right Column */}
                <div className="lg:col-span-5 flex flex-col gap-6">
                  <CognitivePanel latestThreat={latestThreat} token={token} />
                  <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-1 gap-6">
                    <ThreatTimeline threats={threats} token={token} />
                    <BlocklistTable blockedIPs={blockedIPs} />
                  </div>
                </div>

              </div>
            </motion.div>
          ) : activeTab === 'analytics' ? (
            <Analytics key="analytics" threats={threats} endpoints={endpoints} />
          ) : activeTab === 'endpoints' ? (
            <Endpoints 
              key="endpoints" 
              token={token}
              endpoints={endpoints} 
              onIsolate={(id) => setEndpoints(prev => prev.map(ep => ep.id === id ? { ...ep, status: 'ISOLATED' } : ep))}
              onReconnect={(id) => setEndpoints(prev => prev.map(ep => ep.id === id ? { ...ep, status: 'HEALTHY' } : ep))}
            />
          ) : (
            <Settings key="settings" token={token} />
          )}
        </AnimatePresence>

        <footer className="border-t border-slate-800/60 pt-4 pb-2 text-center text-xs text-slate-500">
          AegisNet XDR - ML detection (XGBoost) + LLM analysis (Groq / Gemini) + human-in-the-loop response
        </footer>
      </div>
    </div>
  );
}
