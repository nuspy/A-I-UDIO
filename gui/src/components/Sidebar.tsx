import React from "react";
import {
  Activity,
  AudioLines,
  Cog,
  FlaskConical,
  Mic,
  Phone,
  ServerCog,
  Users,
  Video,
} from "lucide-react";
import { useStatusStore } from "@/stores/statusStore";
import { SessionSection } from "./sections/SessionSection";
import { CallsSection } from "./sections/CallsSection";
import { ComponentsSection } from "./sections/ComponentsSection";
import { SettingsSection } from "./sections/SettingsSection";
import { HandySection } from "./sections/HandySection";
import { VoicesSection } from "./sections/VoicesSection";
import { PersonasSection } from "./sections/PersonasSection";
import { StudioSection } from "./sections/StudioSection";
import { TestsSection } from "./tests/TestsSection";

export type SidebarSection = keyof typeof SECTIONS_CONFIG;

interface IconProps {
  width?: number | string;
  height?: number | string;
  className?: string;
  [key: string]: any;
}

interface SectionConfig {
  label: string;
  icon: React.ComponentType<IconProps>;
  component: React.ComponentType;
}

export const SECTIONS_CONFIG = {
  session: { label: "Sessione", icon: Mic, component: SessionSection },
  calls: { label: "Chiamate", icon: Phone, component: CallsSection },
  components: { label: "Componenti", icon: Activity, component: ComponentsSection },
  tests: { label: "Test guidati", icon: FlaskConical, component: TestsSection },
  voices: { label: "Voci", icon: AudioLines, component: VoicesSection },
  personas: { label: "Identità", icon: Users, component: PersonasSection },
  studio: { label: "Studio", icon: Video, component: StudioSection },
  handy: { label: "Handy", icon: ServerCog, component: HandySection },
  settings: { label: "Impostazioni", icon: Cog, component: SettingsSection },
} as const satisfies Record<string, SectionConfig>;

interface SidebarProps {
  activeSection: SidebarSection;
  onSectionChange: (section: SidebarSection) => void;
}

export const Sidebar: React.FC<SidebarProps> = ({
  activeSection,
  onSectionChange,
}) => {
  const bridgeReachable = useStatusStore((s) => s.bridgeReachable);

  return (
    <div className="flex flex-col w-44 h-full border-e border-mid-gray/20 items-center px-2 shrink-0">
      <div className="flex items-center gap-2 m-4">
        <Phone width={22} height={22} className="text-logo-primary" />
        <span className="font-semibold text-sm leading-tight">
          callAPIcall
          <br />
          <span className="text-xs font-normal text-text/60">Control Center</span>
        </span>
      </div>

      <div
        className={`flex items-center gap-1.5 text-xs mb-2 ${
          bridgeReachable ? "text-green-500" : "text-red-400"
        }`}
        title={bridgeReachable ? "Control server raggiungibile" : "Control server giù"}
      >
        <span
          className={`inline-block w-2 h-2 rounded-full ${
            bridgeReachable ? "bg-green-500" : "bg-red-400"
          }`}
        />
        {bridgeReachable ? "connesso" : "non connesso"}
      </div>

      <div className="flex flex-col w-full items-center gap-1 pt-2 border-t border-mid-gray/20 overflow-y-auto">
        {(Object.entries(SECTIONS_CONFIG) as [SidebarSection, SectionConfig][]).map(
          ([id, section]) => {
            const Icon = section.icon;
            const isActive = activeSection === id;
            return (
              <div
                key={id}
                className={`flex gap-2 items-center p-2 w-full rounded-lg cursor-pointer transition-colors ${
                  isActive
                    ? "bg-logo-primary/80"
                    : "hover:bg-mid-gray/20 hover:opacity-100 opacity-85"
                }`}
                onClick={() => onSectionChange(id)}
              >
                <Icon width={20} height={20} className="shrink-0" />
                <p className="text-sm font-medium truncate" title={section.label}>
                  {section.label}
                </p>
              </div>
            );
          },
        )}
      </div>
    </div>
  );
};
