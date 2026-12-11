"use client";

import { useState } from "react";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { DEFAULT_DEVICE_CATALOG } from "@/lib/deviceTypes";
import { DeviceTile, type DeviceKind } from "@/components/labs/FlowNodes";

const CATEGORIES = [
  { label: "End Devices", ids: ["cisco-pc", "cisco-laptop", "cisco-server", "cisco-cucm", "ip-phone"] },
  { label: "Switches",    ids: ["cisco-2960", "cisco-9300", "cisco-9500"] },
  { label: "Routers",     ids: ["cisco-2911", "cisco-isr4331", "cisco-asr1001x"] },
  { label: "Generic",     ids: ["generic-switch", "generic-router", "generic-hub"] },
  { label: "WAN",         ids: ["internet-cloud"] },
];

/** Left-hand device list; devices are dragged from here onto the canvas. */
export function DevicePalette() {
  const [collapsed, setCollapsed] = useState(false);
  const [closed, setClosed] = useState<Record<string, boolean>>({});
  const [dragging, setDragging] = useState<string | null>(null);

  if (collapsed) {
    return (
      <div className="flex w-9 shrink-0 flex-col items-center border-r border-line bg-panel pt-2">
        <button onClick={() => setCollapsed(false)} title="Show devices" aria-label="Show devices"
          className="rounded p-1.5 text-fg-muted hover:bg-overlay">
          <ChevronRight size={13} />
        </button>
      </div>
    );
  }

  return (
    <div className="flex w-48 shrink-0 select-none flex-col border-r border-line bg-panel">
      <div className="flex h-9 items-center justify-between border-b border-line px-3">
        <span className="text-[10px] font-bold uppercase tracking-widest text-fg-muted">Devices</span>
        <button onClick={() => setCollapsed(true)} title="Hide devices" aria-label="Hide devices"
          className="rounded p-1 text-fg-muted hover:bg-overlay">
          <ChevronLeft size={12} />
        </button>
      </div>

      <p className="m-0 border-b border-line px-3 py-1.5 font-mono text-[10px] text-fg-subtle">
        Drag onto canvas to place
      </p>

      <div className="flex-1 overflow-y-auto pb-2">
        {CATEGORIES.map((cat) => {
          const open = !closed[cat.label];
          const devices = DEFAULT_DEVICE_CATALOG.filter((d) => cat.ids.includes(d.id));
          return (
            <div key={cat.label}>
              <button onClick={() => setClosed((p) => ({ ...p, [cat.label]: open }))} aria-expanded={open}
                className="flex w-full items-center gap-1.5 px-3 py-1.5 text-[10px] font-bold uppercase tracking-wider text-fg-muted">
                <ChevronRight size={10} className={"transition-transform " + (open ? "rotate-90" : "")} />
                {cat.label}
              </button>

              {open && devices.map((device) => {
                const isDragging = dragging === device.id;
                return (
                  <div key={device.id}
                    draggable={device.simulated}
                    onDragStart={(e) => {
                      e.dataTransfer.setData("application/netlab-device", device.id);
                      e.dataTransfer.effectAllowed = "copy";
                      setDragging(device.id);
                    }}
                    onDragEnd={() => setDragging(null)}
                    title={device.simulated ? device.description : "Coming soon"}
                    className={"flex items-center gap-2.5 border-l-2 px-4 py-1.5 transition-colors " +
                      (!device.simulated ? "cursor-not-allowed border-transparent opacity-40"
                        : isDragging ? "cursor-grabbing border-accent bg-accent-subtle"
                        : "cursor-grab border-transparent hover:bg-surface")}>
                    <DeviceTile kind={device.icon as DeviceKind} size={26} />
                    <div>
                      <div className="font-mono text-[11px] font-semibold text-fg">{device.label}</div>
                      {!device.simulated && <div className="font-mono text-[9px] text-danger">soon</div>}
                    </div>
                  </div>
                );
              })}
            </div>
          );
        })}
      </div>
    </div>
  );
}
