import ChatWindow from "./components/ChatWindow";

export default function App() {
  return (
    <div className="mx-auto flex h-screen max-w-4xl flex-col">
      <header className="border-b border-slate-200 bg-white px-4 py-3">
        <h1 className="text-lg font-semibold text-slate-800">
          Airport Investment Agent
        </h1>
        <p className="text-xs text-slate-500">
          Deterministic AIAI analytics · tool-calling agent · provenance on every
          figure
        </p>
      </header>
      <main className="flex-1 overflow-hidden">
        <ChatWindow />
      </main>
    </div>
  );
}
