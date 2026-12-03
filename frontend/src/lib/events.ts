import type { FeedEvent } from "../types";
import { postEvents } from "./api";

const MAX_BUFFER = 25;

export class EventQueue {
  private buffer: FeedEvent[] = [];

  constructor(
    private readonly userId: string,
    private readonly sessionId: string,
  ) {}

  push(event: FeedEvent): void {
    this.buffer.push(event);
    if (this.buffer.length >= MAX_BUFFER) this.flush();
  }

  flush(): void {
    if (this.buffer.length === 0) return;
    const events = this.buffer.splice(0, this.buffer.length);
    postEvents(JSON.stringify({ user_id: this.userId, session_id: this.sessionId, events }));
  }
}
