import { Chat } from "../Chat";

export function ChatPage() {
  return (
    <div className="chat-page">
      <h1>Chat</h1>
      <Chat
        channel="dashboard"
        hint="Ask about your Jobs and Companies, or have the Agent add a Job, change Application Statuses or start a Collection Run."
      />
    </div>
  );
}
