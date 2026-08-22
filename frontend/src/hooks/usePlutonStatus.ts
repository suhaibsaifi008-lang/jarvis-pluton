import { useMemo } from 'react';
import { useAppStore } from '../lib/store';
import type { StreamState, ToolCallInfo } from '../types';
import type { SpeechState } from './useSpeech';

export type PlutonStatus =
  | 'starting'
  | 'offline'
  | 'ready'
  | 'listening'
  | 'transcribing'
  | 'thinking'
  | 'executing'
  | 'speaking'
  | 'error';

export interface PlutonStatusInfo {
  status: PlutonStatus;
  label: string;
  detail?: string;
  activeTool?: string;
}

export interface DeriveStatusParams {
  speechState?: SpeechState;
  speechError?: string | null;
  streamState: StreamState;
  isSpeaking: boolean;
  modelsLoading: boolean;
}

export function derivePlutonStatus({
  speechState = 'idle',
  speechError = null,
  streamState,
  isSpeaking,
  modelsLoading,
}: DeriveStatusParams): PlutonStatusInfo {
  // 1. Voice input states take top priority when user is actively recording/transcribing
  if (speechState === 'recording') {
    return {
      status: 'listening',
      label: 'Listening...',
      detail: 'Speak your request to Pluton',
    };
  }

  if (speechState === 'transcribing') {
    return {
      status: 'transcribing',
      label: 'Transcribing...',
      detail: 'Converting speech to text',
    };
  }

  // 2. Active tool execution or streaming generation
  if (streamState.isStreaming) {
    const runningTool = streamState.activeToolCalls?.find((t) => t.status === 'running');
    if (runningTool) {
      return {
        status: 'executing',
        label: `Executing ${runningTool.tool}...`,
        detail: streamState.phase || `Running ${runningTool.tool}`,
        activeTool: runningTool.tool,
      };
    }

    if (streamState.phase && streamState.phase.toLowerCase().includes('calling')) {
      return {
        status: 'executing',
        label: streamState.phase,
        detail: streamState.phase,
      };
    }

    return {
      status: 'thinking',
      label: streamState.phase || 'Thinking...',
      detail: streamState.phase || 'Generating response',
    };
  }

  // 3. Spoken audio playback
  if (isSpeaking) {
    return {
      status: 'speaking',
      label: 'Speaking...',
      detail: 'Playing voice response',
    };
  }

  // 4. Initial boot / loading
  if (modelsLoading) {
    return {
      status: 'starting',
      label: 'Starting...',
      detail: 'Connecting to Pluton backend',
    };
  }

  // 5. Speech error
  if (speechError) {
    return {
      status: 'error',
      label: 'Error',
      detail: speechError,
    };
  }

  // 6. Default idle ready state
  return {
    status: 'ready',
    label: 'Ready',
    detail: 'Pluton is ready for commands',
  };
}

export function usePlutonStatus(speechState: SpeechState = 'idle', speechError: string | null = null): PlutonStatusInfo {
  const streamState = useAppStore((s) => s.streamState);
  const isSpeaking = useAppStore((s) => s.isSpeaking);
  const modelsLoading = useAppStore((s) => s.modelsLoading);

  return useMemo(
    () =>
      derivePlutonStatus({
        speechState,
        speechError,
        streamState,
        isSpeaking,
        modelsLoading,
      }),
    [speechState, speechError, streamState, isSpeaking, modelsLoading],
  );
}
