import { useState } from "react";
import { NavLink, Navigate, Route, Routes } from "react-router";
import { SettingsDialog } from "./SettingsDialog";
import { ChatPage } from "./pages/ChatPage";
import { JobPage } from "./pages/JobPage";
import { JobsPage } from "./pages/JobsPage";
import { ProfilePage } from "./pages/ProfilePage";
import { SourcesPage } from "./pages/SourcesPage";

export function App() {
  const [settingsOpen, setSettingsOpen] = useState(false);
  return (
    <>
      <header className="topbar">
        <span className="brand">Job Seeker</span>
        <nav>
          <NavLink to="/jobs">Jobs</NavLink>
          <NavLink to="/chat">Chat</NavLink>
          <NavLink to="/profile">Profile</NavLink>
          <NavLink to="/sources">Sources</NavLink>
        </nav>
        <button
          className="icon"
          aria-label="Settings"
          title="Settings"
          onClick={() => setSettingsOpen(true)}
        >
          <GearIcon />
        </button>
      </header>
      <main>
        <Routes>
          <Route path="/" element={<Navigate to="/jobs" replace />} />
          <Route path="/jobs" element={<JobsPage />} />
          <Route path="/jobs/:id" element={<JobPage />} />
          <Route path="/chat" element={<ChatPage />} />
          <Route path="/profile" element={<ProfilePage />} />
          <Route path="/sources" element={<SourcesPage />} />
          <Route path="*" element={<p>This page does not exist.</p>} />
        </Routes>
      </main>
      {settingsOpen && <SettingsDialog close={() => setSettingsOpen(false)} />}
    </>
  );
}

function GearIcon() {
  return (
    <svg
      width="22"
      height="22"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="2"
      aria-hidden="true"
    >
      <circle cx="12" cy="12" r="6.5" />
      <circle cx="12" cy="12" r="2.5" />
      <path
        strokeWidth="3"
        d="M12 5.5V2M12 22v-3.5M5.5 12H2M22 12h-3.5M7.4 7.4 4.9 4.9M19.1 19.1l-2.5-2.5M7.4 16.6l-2.5 2.5M19.1 4.9l-2.5 2.5"
      />
    </svg>
  );
}
