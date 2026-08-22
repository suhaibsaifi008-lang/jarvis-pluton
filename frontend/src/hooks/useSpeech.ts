import { useState, useCallback, useRef, useEffect } from 'react';
import { transcribeAudio, fetchSpeechHealth } from '../lib/api';

export type SpeechState = 'idle' | 'recording' | 'transcribing';

export function classifyMicrophoneError(err: unknown): string {
  if (!err || typeof err !== 'object') {
    return 'Failed to start microphone recording.';
  }
  const errorName = (err as { name?: string }).name || '';
  const errorMessage = (err as { message?: string }).message || '';
  const host = typeof window !== 'undefined' && window.location ? window.location.host : 'localhost:8000';

  switch (errorName) {
    case 'NotAllowedError':
    case 'PermissionDeniedError':
      return `Microphone permission is blocked for ${host}. Please click the camera/microphone icon in your browser address bar to allow microphone access.`;
    case 'NotFoundError':
    case 'DevicesNotFoundError':
      return 'No microphone device was found. Please ensure an audio input device is connected and enabled.';
    case 'NotReadableError':
    case 'TrackStartError':
      return 'The microphone exists but cannot currently be opened. It may be in use by another application or Windows audio service is unavailable.';
    case 'SecurityError':
      return 'Microphone access requires a secure context or localhost.';
    case 'OverconstrainedError':
      return 'No microphone matches the requested audio constraints.';
    case 'AbortError':
      return 'Microphone recording was aborted.';
    default:
      return errorMessage || 'Microphone error occurred.';
  }
}

export function useSpeech() {
  const [state, setState] = useState<SpeechState>('idle');
  const [error, setError] = useState<string | null>(null);
  const [available, setAvailable] = useState(false);
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const chunksRef = useRef<Blob[]>([]);
  const streamRef = useRef<MediaStream | null>(null);

  // Check if speech backend is available on mount
  useEffect(() => {
    fetchSpeechHealth()
      .then((health) => setAvailable(health.available))
      .catch(() => setAvailable(false));
  }, []);

  // Cleanup active audio tracks on unmount
  useEffect(() => {
    return () => {
      streamRef.current?.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
      mediaRecorderRef.current = null;
    };
  }, []);

  const cleanupStream = useCallback(() => {
    if (streamRef.current) {
      streamRef.current.getTracks().forEach((track) => track.stop());
      streamRef.current = null;
    }
  }, []);

  const startRecording = useCallback(async (): Promise<void> => {
    if (mediaRecorderRef.current && mediaRecorderRef.current.state === 'recording') {
      return;
    }
    setError(null);
    cleanupStream();

    if (!navigator.mediaDevices?.getUserMedia) {
      setError('Microphone is not supported in this browser environment.');
      return;
    }

    try {
      const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      streamRef.current = stream;

      const recorder = new MediaRecorder(stream);
      chunksRef.current = [];

      recorder.ondataavailable = (e) => {
        if (e.data.size > 0) chunksRef.current.push(e.data);
      };

      recorder.onerror = (e) => {
        console.warn('[useSpeech] MediaRecorder error:', e);
        cleanupStream();
        setState('idle');
        setError(`Recording error: ${e.error?.message || 'MediaRecorder failed'}`);
      };

      recorder.start();
      mediaRecorderRef.current = recorder;
      setState('recording');
    } catch (err) {
      console.warn('[useSpeech] getUserMedia error:', err);
      cleanupStream();
      const message = classifyMicrophoneError(err);
      setError(message);
      setState('idle');
    }
  }, [cleanupStream]);

  const stopRecording = useCallback(async (): Promise<string> => {
    return new Promise((resolve, reject) => {
      const recorder = mediaRecorderRef.current;
      if (!recorder || recorder.state !== 'recording') {
        cleanupStream();
        setState('idle');
        reject(new Error('Not recording'));
        return;
      }

      recorder.onstop = async () => {
        setState('transcribing');

        // Stop all audio tracks
        cleanupStream();

        const blob = new Blob(chunksRef.current, { type: recorder.mimeType || 'audio/webm' });
        chunksRef.current = [];

        try {
          const result = await transcribeAudio(blob);
          setState('idle');
          resolve(result.text || '');
        } catch (err) {
          setState('idle');
          const msg = err instanceof Error ? err.message : 'Transcription failed';
          setError(msg);
          reject(err);
        }
      };

      try {
        recorder.stop();
      } catch (err) {
        cleanupStream();
        setState('idle');
        reject(err);
      }
    });
  }, [cleanupStream]);

  return {
    state,
    error,
    available,
    startRecording,
    stopRecording,
    isRecording: state === 'recording',
    isTranscribing: state === 'transcribing',
  };
}
