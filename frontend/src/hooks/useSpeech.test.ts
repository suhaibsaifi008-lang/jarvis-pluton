import { describe, expect, it } from 'vitest';
import { classifyMicrophoneError } from './useSpeech';

describe('classifyMicrophoneError', () => {
  it('identifies NotAllowedError as permission blocked with recovery instructions', () => {
    const err = { name: 'NotAllowedError', message: 'Permission denied' };
    const msg = classifyMicrophoneError(err);
    expect(msg).toContain('permission is blocked');
    expect(msg).toContain('address bar');
  });

  it('identifies NotFoundError as no microphone device found', () => {
    const err = { name: 'NotFoundError', message: 'Requested device not found' };
    const msg = classifyMicrophoneError(err);
    expect(msg).toContain('No microphone device was found');
  });

  it('identifies NotReadableError as device in use', () => {
    const err = { name: 'NotReadableError', message: 'Device in use' };
    const msg = classifyMicrophoneError(err);
    expect(msg).toContain('in use by another application');
  });

  it('identifies SecurityError as secure context required', () => {
    const err = { name: 'SecurityError', message: 'Insecure context' };
    const msg = classifyMicrophoneError(err);
    expect(msg).toContain('secure context');
  });

  it('returns generic error message on unknown error object', () => {
    const err = { name: 'CustomError', message: 'Something went wrong' };
    const msg = classifyMicrophoneError(err);
    expect(msg).toBe('Something went wrong');
  });
});
