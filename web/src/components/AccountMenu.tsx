import { ChevronRight, ChevronUp, CircleHelp, ExternalLink, LogOut, Settings, User } from "lucide-react";
import { useRef } from "react";

export function AccountMenu({ imageUrl, name, email, onSettings, onProfile, onSignOut }: {
  imageUrl?: string;
  name?: string;
  email?: string;
  onSettings: () => void;
  onProfile: () => void;
  onSignOut?: () => void;
}) {
  const menu = useRef<HTMLDetailsElement>(null);
  const help = useRef<HTMLDetailsElement>(null);
  const close = (restoreFocus: boolean) => {
    if (!menu.current) return;
    menu.current.open = false;
    if (help.current) help.current.open = false;
    if (restoreFocus) menu.current.querySelector("summary")?.focus();
  };

  return (
    <details className="rail-account-menu" ref={menu}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) close(false);
      }}
      onToggle={(event) => { if (!event.currentTarget.open && help.current) help.current.open = false; }}
      onKeyDown={(event) => {
        if (event.key !== "Escape" || !event.currentTarget.open) return;
        event.stopPropagation();
        if (help.current?.open && help.current.contains(event.target as Node)) {
          help.current.open = false;
          help.current.querySelector("summary")?.focus();
        } else {
          close(true);
        }
      }}>
      <summary aria-label="Account menu">
        <span className="rail-account-avatar">
          {imageUrl ? <img src={imageUrl} alt="" referrerPolicy="no-referrer" /> : <User size={17} aria-hidden="true" />}
        </span>
        <span className="rail-account-label">{name || email || "Account"}</span>
        <ChevronUp size={14} aria-hidden="true" />
      </summary>
      <div className="rail-account-popover">
        <button type="button" onClick={() => { close(true); onSettings(); }}>
          <Settings size={15} aria-hidden="true" /> Settings
        </button>
        <button type="button" onClick={() => { close(true); onProfile(); }}>
          <User size={15} aria-hidden="true" /> Profile
        </button>
        <details className="rail-account-help" ref={help}>
          <summary>
            <CircleHelp size={15} aria-hidden="true" /> Help
            <ChevronRight className="rail-account-help-chevron" size={13} aria-hidden="true" />
          </summary>
          <div className="rail-account-help-links">
            <a href="/privacy.html" target="_blank" rel="noreferrer" onClick={() => close(true)}>
              Privacy Policy <ExternalLink size={13} aria-hidden="true" />
            </a>
            <a href="/terms.html" target="_blank" rel="noreferrer" onClick={() => close(true)}>
              Terms of Service <ExternalLink size={13} aria-hidden="true" />
            </a>
          </div>
        </details>
        <button className="rail-account-sign-out" type="button" disabled={!onSignOut}
          onClick={() => { close(true); onSignOut?.(); }}>
          <LogOut size={15} aria-hidden="true" /> Sign out
        </button>
      </div>
    </details>
  );
}
