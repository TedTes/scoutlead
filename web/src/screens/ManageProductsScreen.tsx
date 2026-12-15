import { Pencil, Trash2 } from "lucide-react";
import { useState } from "react";
import { Modal, useToast } from "../shared-ui";
import { useAppData } from "../state/app-data";
import type { Product } from "../types/domain";

export function ManageProductsScreen() {
  const { products, territories, selectedProductId, territoryApi, autoSaveProduct, refreshAll } = useAppData();
  const { showToast } = useToast();
  const [details, setDetails] = useState<Product>();
  const sorted = [...products].sort((left, right) =>
    Number(Boolean(left.archived_at)) - Number(Boolean(right.archived_at)) ||
    left.product_name.localeCompare(right.product_name),
  );

  return (
    <>
      {sorted.length ? (
        <ul className="account-product-list">
          {sorted.map((product) => {
            const count = territories.filter((search) => search.product_id === product.id && search.status !== "archived").length;
            return (
              <li key={product.id}>
                <button className="account-product-row" type="button" onClick={() => setDetails(product)}>
                  <span className="account-product-name">
                    <strong>{product.product_name}</strong>
                    {product.archived_at ? <span className="account-product-status">Archived</span>
                      : product.id === selectedProductId ? <span className="account-product-status active">Active</span> : null}
                  </span>
                  <small>{count ? `${count} saved ${count === 1 ? "search" : "searches"}` : "No saved searches"}</small>
                  <Pencil className="account-product-edit-icon" size={15} aria-hidden="true" />
                </button>
              </li>
            );
          })}
        </ul>
      ) : <p>No products yet.</p>}
      {details ? (
        <ProductDetailsDialog product={details} onClose={() => setDetails(undefined)}
          onSave={async (changes) => {
            await autoSaveProduct(details.id, changes);
            showToast({ title: "Product saved", tone: "green" });
          }}
          onDelete={async () => {
            await territoryApi.deleteProduct(details.id);
            await refreshAll({ showLoading: false });
            showToast({ title: "Product deleted", tone: "green" });
          }} />
      ) : null}
    </>
  );
}

function ProductDetailsDialog({ product, onClose, onSave, onDelete }: {
  product: Product;
  onClose: () => void;
  onSave: (changes: Partial<Product>) => Promise<void>;
  onDelete: () => Promise<void>;
}) {
  const originalName = product.product_name.trim();
  const originalDescription = (product.product_description || product.offer_summary || "").trim();
  const originalLink = (product.source_url ?? "").trim();
  const [name, setName] = useState(originalName);
  const [description, setDescription] = useState(originalDescription);
  const [link, setLink] = useState(originalLink);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const trimmedName = name.trim();
  const trimmedDescription = description.trim();
  const trimmedLink = link.trim();
  const nameChanged = trimmedName !== originalName;
  const descriptionChanged = trimmedDescription !== originalDescription;
  const linkChanged = trimmedLink !== originalLink;
  const canSave = !busy && trimmedName !== "" && (nameChanged || descriptionChanged || linkChanged);

  if (confirmDelete) {
    const cancelDelete = () => {
      if (busy) return;
      setConfirmDelete(false);
      setError("");
    };
    return (
      <Modal title="Delete product" onClose={cancelDelete}>
        <p>Permanently delete <strong>{product.product_name}</strong> and its saved searches and lead history?</p>
        {error ? <p role="alert">{error}</p> : null}
        <div className="dialog-actions">
          <button autoFocus className="secondary" type="button" disabled={busy} onClick={cancelDelete}>Cancel</button>
          <button className="danger" type="button" disabled={busy} onClick={async () => {
            if (busy) return;
            setBusy(true);
            setError("");
            try {
              await onDelete();
              onClose();
            } catch (cause) {
              setError(cause instanceof Error ? cause.message : "Could not delete the product.");
            } finally {
              setBusy(false);
            }
          }}>{busy ? "Deleting…" : "Delete product"}</button>
        </div>
      </Modal>
    );
  }

  return (
    <Modal title={product.product_name} onClose={() => { if (!busy) onClose(); }}>
      <form onSubmit={async (event) => {
        event.preventDefault();
        if (!canSave) return;
        setBusy(true);
        setError("");
        try {
          const changes: Partial<Product> = {};
          if (nameChanged) changes.product_name = trimmedName;
          if (descriptionChanged) {
            changes.product_description = trimmedDescription || null;
            changes.offer_summary = changes.product_description;
          }
          if (linkChanged) changes.source_url = trimmedLink || null;
          await onSave(changes);
          onClose();
        } catch (cause) {
          setError(cause instanceof Error ? cause.message : "Could not save the product.");
        } finally {
          setBusy(false);
        }
      }}>
        <label className="field">
          <span>Product name</span>
          <input autoFocus required maxLength={255} value={name} disabled={busy}
            onChange={(event) => setName(event.target.value)} />
        </label>
        <label className="field account-product-description">
          <span>Description (optional)</span>
          <textarea rows={4} value={description} disabled={busy}
            onChange={(event) => setDescription(event.target.value)} />
        </label>
        <label className="field">
          <span>Product link (optional)</span>
          <input type="url" placeholder="https://" maxLength={1000} value={link} disabled={busy}
            onChange={(event) => setLink(event.target.value)} />
        </label>
        {error ? <p role="alert">{error}</p> : null}
        <div className="dialog-actions">
          <button className="secondary account-product-delete" type="button" disabled={busy} onClick={() => {
            setError("");
            setConfirmDelete(true);
          }}><Trash2 size={14} aria-hidden="true" /> Delete</button>
          <button className="runbtn" type="submit" disabled={!canSave}>{busy ? "Saving…" : "Save"}</button>
        </div>
      </form>
    </Modal>
  );
}
