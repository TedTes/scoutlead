import { Archive, Copy, Pencil, Plus, Settings } from "lucide-react";
import { useState } from "react";
import { Modal, useToast } from "../shared-ui";
import { useAppData } from "../state/app-data";
import type { Product } from "../types/domain";

type Action = "rename" | "duplicate" | "archive";

export function ManageProductsScreen({ onAdd, onSettings }: {
  onAdd: () => void;
  onSettings: (productId: string) => void;
}) {
  const { products, selectedProductId, territoryApi, autoSaveProduct, refreshAll } = useAppData();
  const { showToast } = useToast();
  const [selection, setSelection] = useState<{ action: Action; product: Product }>();
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const sorted = [...products].sort((left, right) =>
    Number(Boolean(left.archived_at)) - Number(Boolean(right.archived_at)) ||
    left.product_name.localeCompare(right.product_name),
  );

  const open = (action: Action, product: Product) => {
    setName(action === "duplicate" ? `${product.product_name} copy`.slice(0, 255) : product.product_name);
    setError("");
    setSelection({ action, product });
  };

  const save = async () => {
    if (!selection || busy) return;
    const { action, product } = selection;
    setBusy(true);
    setError("");
    try {
      if (action === "rename") {
        await autoSaveProduct(product.id, { product_name: name.trim() });
      } else {
        if (action === "archive") await territoryApi.archiveProduct(product.id);
        else await territoryApi.duplicateProduct(product.id, name.trim());
        await refreshAll({ showLoading: false });
      }
      showToast({
        title: action === "rename" ? "Product renamed" : action === "archive" ? "Product archived" : "Product duplicated",
        tone: "green",
      });
      setSelection(undefined);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "Could not update the product.");
    } finally {
      setBusy(false);
    }
  };

  return (
    <>
      <header className="account-page-heading">
        <h1>Manage products</h1>
        <button className="secondary" type="button" onClick={onAdd}><Plus size={15} /> Add product</button>
      </header>
      {sorted.length ? (
        <ul className="account-product-list">
          {sorted.map((product) => (
            <li key={product.id}>
              <div>
                <strong>{product.product_name}</strong>
                {product.archived_at ? <small>Archived</small> : product.id === selectedProductId ? <small>Current product</small> : null}
              </div>
              <div className="account-product-actions">
                {!product.archived_at ? (
                  <>
                    <button type="button" className="secondary" aria-label={`Settings for ${product.product_name}`} onClick={() => onSettings(product.id)}>
                      <Settings size={14} /> Settings
                    </button>
                    <button type="button" className="secondary" aria-label={`Rename ${product.product_name}`} onClick={() => open("rename", product)}>
                      <Pencil size={14} /> Rename
                    </button>
                  </>
                ) : null}
                <button type="button" className="secondary" aria-label={`Duplicate ${product.product_name}`} onClick={() => open("duplicate", product)}>
                  <Copy size={14} /> Duplicate
                </button>
                {!product.archived_at ? (
                  <button type="button" className="secondary" aria-label={`Archive ${product.product_name}`} onClick={() => open("archive", product)}>
                    <Archive size={14} /> Archive
                  </button>
                ) : null}
              </div>
            </li>
          ))}
        </ul>
      ) : <p>No products yet.</p>}
      {selection ? (
        <Modal title={selection.action === "rename" ? "Rename product" : selection.action === "duplicate" ? "Duplicate product" : "Archive product"}
          onClose={() => { if (!busy) setSelection(undefined); }}>
          <form onSubmit={(event) => { event.preventDefault(); void save(); }}>
            {selection.action === "archive" ? (
              <p>Archive {selection.product.product_name} and pause its saved searches? Its lead history stays in the workspace.</p>
            ) : (
              <label className="field">
                <span>Product name</span>
                <input autoFocus required maxLength={255} value={name} onChange={(event) => setName(event.target.value)} />
              </label>
            )}
            {error ? <p role="alert">{error}</p> : null}
            <div className="dialog-actions">
              <button type="button" className="secondary" disabled={busy} onClick={() => setSelection(undefined)}>Cancel</button>
              <button type="submit" className="runbtn" disabled={busy || (selection.action !== "archive" && !name.trim())}>
                {busy ? "Saving…" : selection.action === "rename" ? "Save name" : selection.action === "duplicate" ? "Duplicate" : "Archive"}
              </button>
            </div>
          </form>
        </Modal>
      ) : null}
    </>
  );
}
