import { useRef } from "react";
import type { ReactNode } from "react";
import { Ellipsis, Plus } from "lucide-react";
import type { LucideIcon } from "lucide-react";

type ChannelActions<Channel extends string> = {
  channels: readonly Channel[];
  label: (channel: Channel) => string;
  onSelect: (channel: Channel) => void;
  onAdd: () => void;
};

export function OutreachChannelBar<Channel extends string>({
  channels, label, selected, tabId, onSelect, onAdd, disabled,
}: ChannelActions<Channel> & { selected: Channel; tabId: string; disabled?: boolean }) {
  if (!channels.length) return null;

  return (
    <div className="outreach-channel-bar">
      <div className="outreach-workspace-tabs" role="tablist" aria-label="Outreach channels">
        {channels.map((channel, index) => (
          <button type="button" role="tab" key={channel} id={`${tabId}-${channel}`}
            className={channel === selected ? "active" : undefined}
            aria-selected={channel === selected} aria-controls={`${tabId}-messages`}
            tabIndex={channel === selected ? 0 : -1}
            onClick={() => onSelect(channel)}
            onKeyDown={(event) => {
              const nextIndex = event.key === "ArrowRight" ? (index + 1) % channels.length
                : event.key === "ArrowLeft" ? (index + channels.length - 1) % channels.length
                : event.key === "Home" ? 0 : event.key === "End" ? channels.length - 1 : -1;
              if (nextIndex === -1) return;
              event.preventDefault();
              const next = channels[nextIndex];
              onSelect(next);
              event.currentTarget.parentElement?.querySelector<HTMLButtonElement>(
                `[data-channel="${next}"]`,
              )?.focus();
            }}
            data-channel={channel}>
            {label(channel)}
          </button>
        ))}
      </div>
      <button type="button" className="outreach-add-channel" aria-label="Add outreach" title="Add outreach"
        disabled={disabled} onClick={onAdd}><Plus size={17} aria-hidden="true" /></button>
    </div>
  );
}

export function OutreachEmptyActions<Channel extends string>({
  channels, label, icon, message, onSelect, onAdd,
}: ChannelActions<Channel> & { icon: (channel: Channel) => LucideIcon; message: string }) {
  return (
    <div className="outreach-empty-actions">
      <p>{message}</p>
      <div className="contacted-actions">
        {channels.slice(0, 3).map((channel) => {
          const Icon = icon(channel);
          return <button type="button" className="secondary" key={channel} onClick={() => onSelect(channel)}>
            <Icon size={15} aria-hidden="true" />{label(channel)}
          </button>;
        })}
        <button type="button" className="secondary outreach-add-channel" aria-label="Add outreach" title="Add outreach"
          onClick={onAdd}><Plus size={17} aria-hidden="true" /></button>
      </div>
    </div>
  );
}

export function OutreachHeaderMenu({ children }: { children: (close: () => void) => ReactNode }) {
  const menu = useRef<HTMLDetailsElement>(null);
  const close = () => {
    if (!menu.current) return;
    menu.current.open = false;
    menu.current.querySelector("summary")?.focus();
  };

  return (
    <details className="outreach-header-more" ref={menu}
      onBlur={(event) => {
        if (!event.currentTarget.contains(event.relatedTarget)) event.currentTarget.open = false;
      }}
      onKeyDown={(event) => {
        if (event.key === "Escape" && event.currentTarget.open) {
          event.stopPropagation();
          close();
        }
      }}>
      <summary aria-label="More lead details" title="More lead details"><Ellipsis size={18} aria-hidden="true" /></summary>
      <div>{children(close)}</div>
    </details>
  );
}
