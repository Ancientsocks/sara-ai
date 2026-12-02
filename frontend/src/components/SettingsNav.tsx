import { Cable, SlidersHorizontal } from "lucide-react";
import { NavLink } from "react-router-dom";

import { cn } from "./ui";

const items = [
  { to: "/settings", label: "General", icon: SlidersHorizontal, end: true },
  { to: "/settings/connections", label: "Connections", icon: Cable, end: false },
];

export function SettingsNav({ active }: { active: "general" | "connections" }) {
  return (
    <nav
      aria-label="Settings sections"
      className="flex gap-1 overflow-x-auto border-b border-line/60 pb-1"
    >
      {items.map((item) => {
        const isActive = active === (item.end ? "general" : "connections");
        return (
          <NavLink
            key={item.to}
            to={item.to}
            end={item.end}
            className={cn(
              "relative flex shrink-0 items-center gap-2 rounded-lg px-3 py-2 text-sm font-medium transition",
              isActive
                ? "bg-elevated text-ink"
                : "text-muted hover:bg-elevated/60 hover:text-ink",
            )}
          >
            <item.icon className="h-4 w-4" />
            {item.label}
          </NavLink>
        );
      })}
    </nav>
  );
}
