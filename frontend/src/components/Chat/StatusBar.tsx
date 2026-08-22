import { usePlutonStatus, type PlutonStatus } from '../../hooks/usePlutonStatus';
import { useAppStore } from '../../lib/store';
import type { SpeechState } from '../../hooks/useSpeech';
import { Mic, Volume2, Globe, Cpu, Loader2, AlertCircle, CheckCircle2, Square } from 'lucide-react';

interface StatusBarProps {
  speechState?: SpeechState;
  speechError?: string | null;
  onStopAudio?: () => void;
}

const STATUS_ICONS: Record<PlutonStatus, typeof Mic> = {
  starting: Loader2,
  offline: AlertCircle,
  ready: CheckCircle2,
  listening: Mic,
  transcribing: Loader2,
  thinking: Cpu,
  executing: Globe,
  speaking: Volume2,
  error: AlertCircle,
};

const STATUS_COLORS: Record<PlutonStatus, { bg: string; text: string; dot: string }> = {
  starting: { bg: 'var(--color-bg-secondary)', text: 'var(--color-text-secondary)', dot: '#94a3b8' },
  offline: { bg: 'color-mix(in srgb, var(--color-error) 15%, transparent)', text: 'var(--color-error)', dot: 'var(--color-error)' },
  ready: { bg: 'transparent', text: 'var(--color-text-tertiary)', dot: '#22c55e' },
  listening: { bg: 'color-mix(in srgb, #ef4444 15%, transparent)', text: '#ef4444', dot: '#ef4444' },
  transcribing: { bg: 'color-mix(in srgb, #3b82f6 15%, transparent)', text: '#3b82f6', dot: '#3b82f6' },
  thinking: { bg: 'color-mix(in srgb, #8b5cf6 15%, transparent)', text: '#8b5cf6', dot: '#8b5cf6' },
  executing: { bg: 'color-mix(in srgb, #f59e0b 15%, transparent)', text: '#f59e0b', dot: '#f59e0b' },
  speaking: { bg: 'color-mix(in srgb, #06b6d4 15%, transparent)', text: '#06b6d4', dot: '#06b6d4' },
  error: { bg: 'color-mix(in srgb, var(--color-error) 15%, transparent)', text: 'var(--color-error)', dot: 'var(--color-error)' },
};

export function StatusBar({ speechState = 'idle', speechError = null, onStopAudio }: StatusBarProps) {
  const statusInfo = usePlutonStatus(speechState, speechError);
  const isSpeaking = useAppStore((s) => s.isSpeaking);
  const setIsSpeaking = useAppStore((s) => s.setIsSpeaking);

  const colors = STATUS_COLORS[statusInfo.status] || STATUS_COLORS.ready;
  const Icon = STATUS_ICONS[statusInfo.status] || CheckCircle2;

  // Don't show redundant clutter if purely idle
  if (statusInfo.status === 'ready') {
    return null;
  }

  const handleStop = () => {
    setIsSpeaking(false);
    onStopAudio?.();
  };

  return (
    <div
      className="flex items-center justify-between px-3 py-1.5 rounded-lg mb-2 text-xs transition-all animate-fadeIn"
      style={{
        background: colors.bg,
        color: colors.text,
        border: `1px solid color-mix(in srgb, ${colors.dot} 30%, transparent)`,
      }}
    >
      <div className="flex items-center gap-2 min-w-0">
        <span
          className="w-2 h-2 rounded-full shrink-0"
          style={{
            background: colors.dot,
            boxShadow: `0 0 6px ${colors.dot}`,
            animation: ['listening', 'thinking', 'executing', 'speaking'].includes(statusInfo.status)
              ? 'pulse 1.5s ease-in-out infinite'
              : 'none',
          }}
        />
        <Icon
          size={13}
          className={['starting', 'transcribing'].includes(statusInfo.status) ? 'animate-spin shrink-0' : 'shrink-0'}
        />
        <span className="font-medium truncate">{statusInfo.label}</span>
      </div>

      {isSpeaking && (
        <button
          type="button"
          onClick={handleStop}
          className="flex items-center gap-1 px-2 py-0.5 rounded text-[11px] font-medium transition-colors cursor-pointer shrink-0"
          style={{
            background: 'var(--color-error)',
            color: 'white',
          }}
          title="Stop voice playback"
        >
          <Square size={10} />
          Stop
        </button>
      )}
    </div>
  );
}
