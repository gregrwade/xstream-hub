import { useEffect, useState } from "react";

export type StreamConnectionState = "connecting" | "live" | "reconnecting";

export function useEventStream<T>(topic: string): {
  data: T | null;
  status: StreamConnectionState;
} {
  const [data, setData] = useState<T | null>(null);
  const [status, setStatus] = useState<StreamConnectionState>("connecting");

  useEffect(() => {
    const url = `/api/v1/events?topics=${encodeURIComponent(topic)}`;
    const es = new EventSource(url);

    es.onopen = () => setStatus("live");
    es.onerror = () => setStatus("reconnecting");

    const onTopicEvent = (ev: MessageEvent<string>) => {
      setStatus("live");
      try {
        setData(JSON.parse(ev.data) as T);
      } catch {
        // Ignore malformed event payloads
      }
    };

    es.addEventListener(topic, onTopicEvent as EventListener);

    return () => {
      es.removeEventListener(topic, onTopicEvent as EventListener);
      es.close();
    };
  }, [topic]);

  return { data, status };
}
