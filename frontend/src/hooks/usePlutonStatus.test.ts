import { afterEach, beforeEach, describe, it, expect } from 'vitest';
import type { StreamState } from '../types';

class MemoryStorage {
  private store = new Map<string, string>();
  getItem(key: string): string | null { return this.store.get(key) ?? null; }
  setItem(key: string, value: string): void { this.store.set(key, String(value)); }
}

(globalThis as unknown as { localStorage: MemoryStorage }).localStorage = new MemoryStorage();

const defaultStreamState: StreamState = {
  conversationId: null,
  isStreaming: false,
  phase: '',
  elapsedMs: 0,
  activeToolCalls: [],
  content: '',
};

describe('derivePlutonStatus', () => {
  it('returns ready status by default when idle', async () => {
    const { derivePlutonStatus } = await import('./usePlutonStatus');
    const res = derivePlutonStatus({
      speechState: 'idle',
      speechError: null,
      streamState: defaultStreamState,
      isSpeaking: false,
      modelsLoading: false,
    });
    expect(res.status).toBe('ready');
  });

  it('returns listening status when speech is recording', async () => {
    const { derivePlutonStatus } = await import('./usePlutonStatus');
    const res = derivePlutonStatus({
      speechState: 'recording',
      speechError: null,
      streamState: defaultStreamState,
      isSpeaking: false,
      modelsLoading: false,
    });
    expect(res.status).toBe('listening');
    expect(res.label).toBe('Listening...');
  });

  it('returns transcribing status when speech is transcribing', async () => {
    const { derivePlutonStatus } = await import('./usePlutonStatus');
    const res = derivePlutonStatus({
      speechState: 'transcribing',
      speechError: null,
      streamState: defaultStreamState,
      isSpeaking: false,
      modelsLoading: false,
    });
    expect(res.status).toBe('transcribing');
    expect(res.label).toBe('Transcribing...');
  });

  it('returns thinking status during active streaming without tool calls', async () => {
    const { derivePlutonStatus } = await import('./usePlutonStatus');
    const res = derivePlutonStatus({
      speechState: 'idle',
      speechError: null,
      streamState: {
        ...defaultStreamState,
        isStreaming: true,
        phase: 'Thinking...',
      },
      isSpeaking: false,
      modelsLoading: false,
    });
    expect(res.status).toBe('thinking');
    expect(res.label).toBe('Thinking...');
  });

  it('returns executing status when a tool is running', async () => {
    const { derivePlutonStatus } = await import('./usePlutonStatus');
    const res = derivePlutonStatus({
      speechState: 'idle',
      speechError: null,
      streamState: {
        ...defaultStreamState,
        isStreaming: true,
        phase: 'Calling browser_open...',
        activeToolCalls: [
          { id: 't1', tool: 'browser_open', arguments: '{"url":"https://youtube.com"}', status: 'running' },
        ],
      },
      isSpeaking: false,
      modelsLoading: false,
    });
    expect(res.status).toBe('executing');
    expect(res.activeTool).toBe('browser_open');
    expect(res.label).toBe('Executing browser_open...');
  });

  it('returns speaking status when voice is outputting audio', async () => {
    const { derivePlutonStatus } = await import('./usePlutonStatus');
    const res = derivePlutonStatus({
      speechState: 'idle',
      speechError: null,
      streamState: defaultStreamState,
      isSpeaking: true,
      modelsLoading: false,
    });
    expect(res.status).toBe('speaking');
    expect(res.label).toBe('Speaking...');
  });

  it('returns starting status when models are loading on boot', async () => {
    const { derivePlutonStatus } = await import('./usePlutonStatus');
    const res = derivePlutonStatus({
      speechState: 'idle',
      speechError: null,
      streamState: defaultStreamState,
      isSpeaking: false,
      modelsLoading: true,
    });
    expect(res.status).toBe('starting');
  });

  it('returns error status when speech error is present', async () => {
    const { derivePlutonStatus } = await import('./usePlutonStatus');
    const res = derivePlutonStatus({
      speechState: 'idle',
      speechError: 'Microphone access denied',
      streamState: defaultStreamState,
      isSpeaking: false,
      modelsLoading: false,
    });
    expect(res.status).toBe('error');
    expect(res.detail).toBe('Microphone access denied');
  });
});
