import { Check, ChevronDown, Layers, Plus, Settings } from "lucide-react";
import { useEffect, useId, useRef, useState, type KeyboardEvent } from "react";
import type { Product, WorkspaceLeadCounts } from "../types/domain";

const productColors = ["#347fc4", "#168768", "#bf5838", "#795bb1", "#a57421", "#1d8191"];

function productColor(id: string) {
  let hash = 0;
  for (const char of id) hash = (Math.imul(31, hash) + char.charCodeAt(0)) >>> 0;
  return productColors[hash % productColors.length];
}

export function ProductSwitcher({ products, selectedId, allowAllProducts, countsByProduct, onSelect, onNewProduct, onManageProducts }: {
  products: Product[];
  selectedId: string;
  allowAllProducts?: boolean;
  countsByProduct?: Record<string, WorkspaceLeadCounts>;
  onSelect: (id: string) => void;
  onNewProduct: () => void;
  onManageProducts: () => void;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const menu = useRef<HTMLDivElement>(null);
  const menuId = useId();
  const active = products.find((product) => product.id === selectedId);
  const activeLabel = active?.product_name ?? (allowAllProducts ? "All products" : "Choose product");

  useEffect(() => {
    if (!open) return;
    const current = menu.current?.querySelector<HTMLButtonElement>("[aria-checked='true']");
    (current ?? menu.current?.querySelector("button"))?.focus();

    const dismiss = (event: PointerEvent) => {
      if (event.target instanceof Node && !root.current?.contains(event.target)) setOpen(false);
    };
    document.addEventListener("pointerdown", dismiss);
    return () => document.removeEventListener("pointerdown", dismiss);
  }, [open]);

  const close = () => {
    setOpen(false);
    trigger.current?.focus();
  };

  const navigate = (event: KeyboardEvent<HTMLDivElement>) => {
    if (event.key === "Escape" || event.key === "Tab") {
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopPropagation();
      }
      close();
      return;
    }
    const items = Array.from(event.currentTarget.querySelectorAll("button"));
    const index = items.findIndex((item) => item === document.activeElement);
    let next: number;
    switch (event.key) {
      case "ArrowDown": next = (index + 1) % items.length; break;
      case "ArrowUp": next = (index - 1 + items.length) % items.length; break;
      case "Home": next = 0; break;
      case "End": next = items.length - 1; break;
      default: return;
    }
    event.preventDefault();
    items[next]?.focus();
  };

  return (
    <div className="product-switcher" ref={root} onBlur={(event) => {
      if (event.relatedTarget && !event.currentTarget.contains(event.relatedTarget)) setOpen(false);
    }}>
      <button className="product-switcher-trigger" type="button" ref={trigger}
        aria-label={active ? `Active product: ${active.product_name}` : activeLabel}
        title={active?.product_name} aria-haspopup="menu" aria-controls={open ? menuId : undefined} aria-expanded={open}
        onClick={() => setOpen((current) => !current)} onKeyDown={(event) => {
          if (event.key !== "ArrowDown" && event.key !== "ArrowUp") return;
          event.preventDefault();
          setOpen(true);
        }}>
        {active ? (
          <span className="product-switcher-marker" style={{ backgroundColor: productColor(active.id) }} aria-hidden="true" />
        ) : allowAllProducts ? (
          <Layers size={15} aria-hidden="true" />
        ) : null}
        <span className="product-switcher-label">{activeLabel}</span>
        <ChevronDown className="product-selector-caret" size={15} aria-hidden="true" />
      </button>
      {open ? (
        <div className="context-menu-panel product-switcher-menu" id={menuId} role="menu" aria-label="Products" ref={menu} onKeyDown={navigate}>
          {allowAllProducts ? (
            <button className="context-menu-option" type="button" role="menuitemradio" aria-checked={!active} tabIndex={-1}
              onClick={() => { close(); onSelect(""); }}>
              <Layers size={15} aria-hidden="true" />
              <strong>All products</strong>
              <span className="product-switcher-count" aria-hidden="true" />
              <Check className="product-selector-check" size={15} aria-hidden="true" />
            </button>
          ) : null}
          {products.map((product) => {
            const selected = product.id === selectedId;
            const count = countsByProduct ? countsByProduct[product.id]?.leads ?? 0 : undefined;
            return (
              <button key={product.id} className="context-menu-option" type="button" role="menuitemradio"
                aria-checked={selected} tabIndex={-1}
                aria-label={count === undefined ? undefined : `${product.product_name}, ${count} ${count === 1 ? "lead" : "leads"}`}
                onClick={() => { close(); onSelect(product.id); }}>
                <span className="product-switcher-marker" style={{ backgroundColor: productColor(product.id) }} aria-hidden="true" />
                <strong>{product.product_name}</strong>
                <span className="product-switcher-count" aria-hidden="true">{count}</span>
                <Check className="product-selector-check" size={15} aria-hidden="true" />
              </button>
            );
          })}
          <div className="product-switcher-divider" role="separator" />
          <button className="context-menu-option product-switcher-action" type="button" role="menuitem" tabIndex={-1}
            onClick={() => { close(); onNewProduct(); }}>
            <Plus size={15} aria-hidden="true" /> New product
          </button>
          <button className="context-menu-option product-switcher-action" type="button" role="menuitem" tabIndex={-1}
            onClick={() => { close(); onManageProducts(); }}>
            <Settings size={15} aria-hidden="true" /> Manage products
          </button>
        </div>
      ) : null}
    </div>
  );
}
