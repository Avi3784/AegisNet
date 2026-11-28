// Single source of truth for backend URLs (previously copy-pasted - and in places hard-coded to localhost).
export const API_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000';

export const WS_URL =
  import.meta.env.VITE_WS_URL ||
  `${API_URL.replace(/^http/, 'ws')}/ws/live-feed`;
