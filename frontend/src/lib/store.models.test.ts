import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { ModelInfo } from '../types';

class MemoryStorage {
  private store = new Map<string, string>();

  getItem(key: string): string | null {
    return this.store.get(key) ?? null;
  }

  setItem(key: string, value: string): void {
    this.store.set(key, String(value));
  }

  removeItem(key: string): void {
    this.store.delete(key);
  }
}

const model = (id: string): ModelInfo => ({
  id,
  object: 'model',
  created: 0,
  owned_by: 'openjarvis',
});

beforeEach(() => {
  vi.resetModules();
  (globalThis as unknown as { localStorage: MemoryStorage }).localStorage =
    new MemoryStorage();
});

afterEach(() => {
  (globalThis as unknown as { localStorage?: MemoryStorage }).localStorage =
    undefined;
});

describe('setModels', () => {
  it('does not select an embedding-only model', async () => {
    const { useAppStore } = await import('./store');

    useAppStore.getState().setModels([model('nomic-embed-text')]);

    expect(useAppStore.getState().selectedModel).toBe('');
  });

  it('clears a missing selection when no chat fallback exists', async () => {
    const { useAppStore } = await import('./store');
    useAppStore.getState().setSelectedModel('deleted-chat-model');

    useAppStore.getState().setModels([model('nomic-embed-text')]);

    expect(useAppStore.getState().selectedModel).toBe('');
  });

  it('replaces an embedding selection with an available chat model', async () => {
    const { useAppStore } = await import('./store');
    useAppStore.getState().setSelectedModel('all-minilm:latest');

    useAppStore.getState().setModels([
      model('all-minilm:latest'),
      model('qwen3.5:4b'),
    ]);

    expect(useAppStore.getState().selectedModel).toBe('qwen3.5:4b');
  });

  it('persists selectedModel in localStorage and survives store reloads', async () => {
    const { useAppStore } = await import('./store');
    useAppStore.getState().setSelectedModel('qwen3.5:4b');
    expect(useAppStore.getState().selectedModel).toBe('qwen3.5:4b');

    vi.resetModules();
    const reloaded = await import('./store');
    expect(reloaded.useAppStore.getState().selectedModel).toBe('qwen3.5:4b');
  });

  it('survives createConversation without clearing selectedModel', async () => {
    const { useAppStore } = await import('./store');
    useAppStore.getState().setSelectedModel('qwen3.5:4b');

    useAppStore.getState().createConversation();

    expect(useAppStore.getState().selectedModel).toBe('qwen3.5:4b');
    const activeId = useAppStore.getState().activeId;
    expect(activeId).toBeTruthy();
    const conv = useAppStore.getState().conversations.find((c) => c.id === activeId);
    expect(conv?.model).toBe('qwen3.5:4b');
  });
});
