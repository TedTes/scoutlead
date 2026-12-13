import { Boxes, ChevronDown, CreditCard, Download, Plug, Sparkles, User } from "lucide-react";
import { useRef } from "react";

export const accountSections = [
  { id: "products", label: "Manage products", icon: Boxes },
  { id: "integrations", label: "Integrations", icon: Plug },
  { id: "models", label: "AI models", icon: Sparkles },
  { id: "billing", label: "Billing and usage", icon: CreditCard },
  { id: "account", label: "Account", icon: User },
] as const;

export type AccountSection = typeof accountSections[number]["id"];

export function AccountMenu({ imageUrl, name, email, canExport, onSelect, onExport }: {
  imageUrl?: string;
  name?: string;
  email?: string;
  canExport: boolean;
  onSelect: (section: AccountSection) => void;
  onExport: () => void;
}) {
  const menu = useRef<HTMLDetailsElement>(null);
  const close = () => {
    if (!menu.current) return;
    menu.current.open = false;
    menu.current.querySelector("summary")?.focus();
  };
  const items = accountSections.map(({ id, label, icon: Icon }) => (
    <button key={id} type="button" onClick={() => { close(); onSelect(id); }}>
      <Icon size={15} aria-hidden="true" /> {label}
    </button>
  ));

  return (
    <details className="rail-account-menu" ref={menu}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false;
      }}
      onKeyDown={(event) => {
        if (event.key === "Escape" && event.currentTarget.open) { event.stopPropagation(); close(); }
      }}>
      <summary aria-label="Account menu">
        <span className="rail-account-avatar">
          {imageUrl ? <img src={imageUrl} alt="" referrerPolicy="no-referrer" /> : <User size={17} aria-hidden="true" />}
        </span>
        <span className="rail-account-label">{name || email || "Account"}</span>
        <ChevronDown size={14} aria-hidden="true" />
      </summary>
      <div className="rail-account-popover">
        {items.slice(0, 3)}
        <button type="button" disabled={!canExport} onClick={() => { close(); onExport(); }}>
          <Download size={15} aria-hidden="true" /> Export workspace
        </button>
        {items.slice(3)}
      </div>
    </details>
  );
}
