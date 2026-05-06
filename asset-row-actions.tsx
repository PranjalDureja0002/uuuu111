"use client";

import { useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import { CheckCircle2, MoreHorizontal, Pencil, Trash2, X } from "lucide-react";
import { toast } from "sonner";

import { api } from "@/lib/api";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { Textarea } from "@/components/ui/textarea";
import { Button } from "@/components/ui/button";
import type { AssetSummary, SessionUser, Taxonomy } from "@/types";

const SENSITIVITY = [
  { value: "public_to_practice", label: "Public to practice" },
  { value: "restricted", label: "Restricted" },
  { value: "confidential", label: "Confidential" },
  { value: "embargoed", label: "Embargoed" },
];

interface Props {
  asset: AssetSummary;
}

export function AssetRowActions({ asset }: Props) {
  const router = useRouter();
  const [user, setUser] = useState<SessionUser | null | undefined>(undefined);
  const [open, setOpen] = useState(false);
  const [mode, setMode] = useState<"closed" | "menu" | "edit" | "confirmDelete">("closed");
  const [taxonomies, setTaxonomies] = useState<Record<string, Taxonomy>>({});

  // editable state
  const [title, setTitle] = useState(asset.title);
  const [description, setDescription] = useState(asset.description || "");
  const [assetTypeId, setAssetTypeId] = useState("");
  const [sensitivity, setSensitivity] = useState(asset.sensitivity_tier);
  const [submitting, setSubmitting] = useState(false);

  useEffect(() => {
    api.get<SessionUser | null>("/api/auth/me").then(setUser).catch(() => setUser(null));
  }, []);

  useEffect(() => {
    if (mode === "edit" && Object.keys(taxonomies).length === 0) {
      api.get<Taxonomy[]>("/api/taxonomies").then((rows) => {
        const map: Record<string, Taxonomy> = {};
        for (const t of rows) map[t.name] = t;
        setTaxonomies(map);
        // Match the asset_type back to its id by name
        if (asset.asset_type && map.asset_type) {
          const match = map.asset_type.values.find((v) => v.value === asset.asset_type);
          if (match) setAssetTypeId(match.id);
        }
      });
    }
  }, [mode, taxonomies, asset.asset_type]);

  if (user === undefined || user === null) return null;

  const canEdit = user.is_admin || asset.uploaded_by_username === user.username;
  if (!canEdit) return null;

  async function handleSave() {
    setSubmitting(true);
    try {
      await api.patch(`/api/upload/assets/${asset.id}`, {
        title: title.trim(),
        description: description || null,
        asset_type_value_id: assetTypeId || null,
        sensitivity_tier: sensitivity,
      });
      toast.success("Asset updated");
      setMode("closed");
      router.refresh();
    } catch (e) {
      toast.error("Could not update asset", { description: (e as Error).message });
    } finally {
      setSubmitting(false);
    }
  }

  async function handleDelete() {
    setSubmitting(true);
    try {
      await api.delete(`/api/upload/assets/${asset.id}`);
      toast.success("Asset deleted");
      setMode("closed");
      router.refresh();
    } catch (e) {
      toast.error("Could not delete asset", { description: (e as Error).message });
      setSubmitting(false);
    }
  }

  return (
    <div className="relative inline-block">
      {mode === "closed" && (
        <button
          type="button"
          onClick={() => setMode("menu")}
          className="inline-flex h-9 w-9 items-center justify-center border border-pwc-mist bg-white text-pwc-steel transition-colors hover:border-pwc-orange hover:text-pwc-orange"
          aria-label="Asset actions"
        >
          <MoreHorizontal className="h-4 w-4" />
        </button>
      )}

      {mode === "menu" && (
        <div className="absolute right-0 top-0 z-10 w-44 border border-pwc-mist bg-white shadow-[0_10px_30px_rgba(0,0,0,0.08)]">
          <button
            type="button"
            onClick={() => setMode("edit")}
            className="flex w-full items-center gap-2 px-4 py-3 text-left text-sm text-pwc-ink hover:bg-pwc-cream"
          >
            <Pencil className="h-3.5 w-3.5" />
            Edit metadata
          </button>
          <button
            type="button"
            onClick={() => setMode("confirmDelete")}
            className="flex w-full items-center gap-2 border-t border-pwc-mist px-4 py-3 text-left text-sm text-pwc-rose hover:bg-pwc-rose/5"
          >
            <Trash2 className="h-3.5 w-3.5" />
            Delete asset
          </button>
          <button
            type="button"
            onClick={() => setMode("closed")}
            className="flex w-full items-center justify-center border-t border-pwc-mist px-4 py-2 text-xs text-pwc-steel hover:bg-pwc-cream"
          >
            Cancel
          </button>
        </div>
      )}

      {mode === "edit" && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-pwc-ink/40 p-4">
          <div className="w-full max-w-lg border border-pwc-mist bg-white p-6 shadow-[0_24px_60px_rgba(0,0,0,0.2)]">
            <div className="flex items-center justify-between">
              <h3 className="font-display text-xl font-semibold tracking-tight">Edit asset</h3>
              <button
                type="button"
                onClick={() => setMode("closed")}
                className="text-pwc-steel hover:text-pwc-ink"
                aria-label="Close"
              >
                <X className="h-4 w-4" />
              </button>
            </div>

            <div className="mt-5 space-y-4">
              <div>
                <Label>Title</Label>
                <Input className="mt-2" value={title} onChange={(e) => setTitle(e.target.value)} />
              </div>
              <div>
                <Label>Description</Label>
                <Textarea
                  className="mt-2"
                  rows={3}
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                />
              </div>
              <div className="grid gap-3 md:grid-cols-2">
                <div>
                  <Label>Asset type</Label>
                  <Select
                    className="mt-2"
                    value={assetTypeId}
                    onChange={(e) => setAssetTypeId(e.target.value)}
                  >
                    <option value="">Select…</option>
                    {(taxonomies.asset_type?.values || []).map((v) => (
                      <option key={v.id} value={v.id}>
                        {v.value}
                      </option>
                    ))}
                  </Select>
                </div>
                <div>
                  <Label>Sensitivity</Label>
                  <Select
                    className="mt-2"
                    value={sensitivity}
                    onChange={(e) => setSensitivity(e.target.value)}
                  >
                    {SENSITIVITY.map((s) => (
                      <option key={s.value} value={s.value}>
                        {s.label}
                      </option>
                    ))}
                  </Select>
                </div>
              </div>
            </div>

            <div className="mt-6 flex justify-end gap-2">
              <Button variant="ghost" onClick={() => setMode("closed")} disabled={submitting}>
                Cancel
              </Button>
              <Button variant="primary" onClick={handleSave} disabled={submitting}>
                <CheckCircle2 className="h-4 w-4" />
                {submitting ? "Saving…" : "Save changes"}
              </Button>
            </div>
          </div>
        </div>
      )}

      {mode === "confirmDelete" && (
        <div className="absolute right-0 top-0 z-10 w-72 border-2 border-pwc-rose bg-white p-4 shadow-[0_10px_30px_rgba(0,0,0,0.12)]">
          <div className="text-sm font-semibold text-pwc-ink">Delete this asset?</div>
          <div className="mt-1 text-xs text-pwc-steel">
            "{asset.title}" will be permanently removed. This can't be undone.
          </div>
          <div className="mt-4 flex justify-end gap-2">
            <button
              type="button"
              onClick={() => setMode("closed")}
              disabled={submitting}
              className="text-xs text-pwc-steel hover:text-pwc-ink"
            >
              Cancel
            </button>
            <Button
              type="button"
              size="sm"
              variant="destructive"
              onClick={handleDelete}
              disabled={submitting}
              className="h-7 px-3 text-xs"
            >
              {submitting ? "Deleting…" : "Yes, delete"}
            </Button>
          </div>
        </div>
      )}
    </div>
  );
}
