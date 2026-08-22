/**
 * One screen, three tabs: scenarios, runs, and the examples the bot has learned.
 *
 * Tabs rather than three sidebar entries because they are one workflow — you
 * write a scenario, you run it, you read the transcript, you correct an answer.
 * Splitting that across the nav would make the loop feel like three tools.
 */

import { useState } from "react";

import { FewShotsPanel } from "./few-shots-panel";
import { RunsPanel } from "./runs-panel";
import { ScenariosPanel } from "./scenarios-panel";

const TABS = [
  { key: "scenarios", label: "Kịch bản" },
  { key: "runs", label: "Lần chạy" },
  { key: "few-shots", label: "Ví dụ đã dạy" },
] as const;

type TabKey = (typeof TABS)[number]["key"];

export function TrainingPage() {
  const [tab, setTab] = useState<TabKey>("scenarios");

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-center gap-3">
        <h1 className="text-lg font-semibold">Huấn luyện &amp; kịch bản</h1>
        <nav className="ml-auto flex items-center gap-1 rounded-lg border border-slate-200 bg-white p-1">
          {TABS.map((item) => (
            <button
              key={item.key}
              type="button"
              onClick={() => setTab(item.key)}
              className={`rounded-md px-3 py-1.5 text-sm font-medium transition ${
                tab === item.key
                  ? "bg-teal-700 text-white"
                  : "text-slate-600 hover:bg-slate-100"
              }`}
            >
              {item.label}
            </button>
          ))}
        </nav>
      </div>

      {tab === "scenarios" && <ScenariosPanel />}
      {tab === "runs" && <RunsPanel />}
      {tab === "few-shots" && <FewShotsPanel />}
    </div>
  );
}
