import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { api } from "../../api/client";
import { friendly } from "../../api/errors";
import { useNodeHardware } from "../../api/queries";
import type { HardwareDevice, HardwareOverride, NodeHardware, NodeInfo, ValueState } from "../../api/types";
import { Button, Card, Chip, Dialog, SelectField, Spinner, TextField } from "../../components/ui";
import { useToast } from "../../state/toast";

const STATE_LABEL: Record<ValueState, string> = {
  detected: "Detected",
  estimated: "Estimated",
  unknown: "Unknown",
  set_by_you: "Set by you",
};

const BACKEND_LABEL: Record<HardwareDevice["backend"], string> = {
  cuda: "CUDA",
  rocm: "ROCm",
  metal: "Metal",
  vulkan: "Vulkan",
  none: "not used",
};

const SIMD_LABEL: Record<string, string> = {
  avx512: "AVX-512",
  avx2: "AVX2",
  avx: "AVX",
  neon: "NEON",
  sve: "SVE",
  rvv: "RISC-V V",
  none: "no SIMD",
};

const gb = (value: number | null | undefined) => (value == null ? "unknown" : `${value} GB`);

function StateChip({ state }: { state: ValueState }) {
  return (
    <Chip small title={state === "set_by_you" ? "You set this value" : undefined}>
      {STATE_LABEL[state]}
    </Chip>
  );
}

function memoryKind(device: HardwareDevice): string {
  if (device.memory_kind === "unified") return "unified memory";
  if (device.memory_kind === "shared") return "shared with system RAM";
  return device.integrated ? "carve-out" : "dedicated";
}

/** What this computer has, device by device, with how sure Lycosa is about
 * each value. The owner can correct memory or add a device the probes missed
 * (Sprint 17 Phase B). */
export function HardwareCard({ node }: { node: NodeInfo }) {
  const hw = useNodeHardware(node.id);
  const toast = useToast();
  const queries = useQueryClient();
  const [refreshing, setRefreshing] = useState(false);
  const [editing, setEditing] = useState(false);
  const online = node.status === "online";

  const refresh = async () => {
    setRefreshing(true);
    try {
      const fresh = await api.refreshNodeHardware(node.id);
      queries.setQueryData(["nodes", node.id, "hardware"], fresh);
      toast.show("Hardware refreshed");
    } catch (e) {
      toast.show(friendly(e), "error");
    } finally {
      void queries.invalidateQueries({ queryKey: ["nodes", node.id], exact: true });
      void queries.invalidateQueries({ queryKey: ["nodes", node.id, "recommendations"] });
      setRefreshing(false);
    }
  };

  const actions = hw.data ? (
    <div className="row" style={{ gap: 6 }}>
      <Button variant="text" busy={refreshing} disabled={!online || refreshing} onClick={() => void refresh()}>
        Refresh
      </Button>
      <Button variant="text" onClick={() => setEditing(true)}>
        Edit
      </Button>
    </div>
  ) : undefined;

  return (
    <Card title="Hardware" icon="memory" actions={actions}>
      {hw.isPending ? (
        <Spinner />
      ) : hw.isError ? (
        <p className="error-text">Failed to load hardware: {friendly(hw.error)}</p>
      ) : (
        <HardwareBody hw={hw.data} />
      )}
      {editing && hw.data && (
        <EditHardwareDialog
          node={node}
          hw={hw.data}
          onClose={() => setEditing(false)}
          onSaved={(saved) => {
            queries.setQueryData(["nodes", node.id, "hardware"], saved);
            void queries.invalidateQueries({ queryKey: ["nodes", node.id, "recommendations"] });
            setEditing(false);
            toast.show("Hardware updated");
          }}
        />
      )}
    </Card>
  );
}

function HardwareBody({ hw }: { hw: NodeHardware }) {
  const cpu = hw.cpu;
  const cores =
    cpu.physical_cores && cpu.logical_cores && cpu.physical_cores !== cpu.logical_cores
      ? `${cpu.physical_cores} cores / ${cpu.logical_cores} threads`
      : `${cpu.logical_cores ?? "?"} cores`;
  const real = hw.devices.filter((d) => !d.virtual);
  const ollama = hw.runtime.ollama;
  return (
    <div className="stack-8">
      <dl className="kv">
        <dt>CPU</dt>
        <dd>
          {cpu.model ?? "unknown"} ({cores}
          {cpu.sockets > 1 ? `, ${cpu.sockets} sockets` : ""}) · {SIMD_LABEL[cpu.simd] ?? cpu.simd}
        </dd>
        <dt>RAM</dt>
        <dd>
          <span>{gb(hw.ram_gb)}</span> <StateChip state={hw.ram_state} />
          {hw.available_ram_gb != null && <span className="small muted"> · {hw.available_ram_gb} GB free now</span>}
          {hw.memory.limit_gb != null && <span className="small muted"> · limited by the container</span>}
        </dd>
        <dt>Model storage</dt>
        <dd>
          {hw.disk.free_gb != null ? `${hw.disk.free_gb} GB free` : "unknown"}
          {hw.disk.path && <span className="small muted mono"> · {hw.disk.path}</span>}
        </dd>
        <dt>OS</dt>
        <dd>
          {[hw.host.os, hw.host.arch].filter(Boolean).join(" · ") || "—"}
          {hw.host.virtualization !== "none" && ` · ${hw.host.virtualization.toUpperCase()}`}
        </dd>
        <dt>Ollama</dt>
        <dd>
          {ollama.installed
            ? `${ollama.running ? "running" : "installed, not running"}${ollama.version ? ` · ${ollama.version}` : ""} · ${ollama.models.length} model${ollama.models.length === 1 ? "" : "s"}`
            : "not found"}
        </dd>
      </dl>
      <div className="stack-8" aria-label="Graphics and accelerators">
        <span className="small muted">GPUs</span>
        {real.length === 0 && <p className="small">No GPU found: models run on the CPU.</p>}
        {real.map((device) => (
          <div key={device.key} className="row top" data-testid={`device-${device.key}`}>
            <div className="grow">
              <div>
                {device.name}
                {device.added_by_you ? " (added by you)" : ""}
              </div>
              <div className="small muted">
                {gb(device.memory_gb)} {device.memory_gb != null ? memoryKind(device) : ""} · {BACKEND_LABEL[device.backend]}
                {device.compute ? ` · ${device.compute}` : ""}
                {device.reason ? ` · ${device.reason}` : ""}
              </div>
            </div>
            <StateChip state={device.memory_state} />
          </div>
        ))}
        {hw.npus.map((npu) => (
          <div key={npu.key} className="row top">
            <div className="grow">
              <div>{npu.name}</div>
              <div className="small muted">NPU · {npu.note ?? "not used by current runtimes"}</div>
            </div>
          </div>
        ))}
      </div>
      {hw.notes.length > 0 && (
        <ul className="small muted" style={{ margin: 0, paddingLeft: 18 }}>
          {hw.notes.map((note) => (
            <li key={note}>{note}</li>
          ))}
        </ul>
      )}
    </div>
  );
}

type DraftDevice = { key: string; name: string; detected: number | null; memory: string };
type NewDevice = { name: string; memory: string; backend: HardwareDevice["backend"] };

function parseGb(text: string): number | null | "bad" {
  const trimmed = text.trim();
  if (!trimmed) return null;
  const value = Number(trimmed);
  return Number.isFinite(value) && value > 0 && value <= 4096 ? value : "bad";
}

function EditHardwareDialog({
  node,
  hw,
  onClose,
  onSaved,
}: {
  node: NodeInfo;
  hw: NodeHardware;
  onClose: () => void;
  onSaved: (hw: NodeHardware) => void;
}) {
  const toast = useToast();
  const byKey = new Map(hw.overrides.map((o) => [o.device_key, o]));
  const [ram, setRam] = useState(hw.ram_state === "set_by_you" && hw.ram_gb ? String(hw.ram_gb) : "");
  const [devices, setDevices] = useState<DraftDevice[]>(
    hw.devices
      .filter((d) => !d.virtual && !d.added_by_you)
      .map((d) => ({
        key: d.key,
        name: d.name,
        detected: d.detected_memory_gb,
        memory: byKey.get(d.key)?.memory_gb ? String(byKey.get(d.key)!.memory_gb) : "",
      })),
  );
  const [added, setAdded] = useState<NewDevice[]>(
    hw.overrides
      .filter((o) => o.added)
      .map((o) => ({ name: o.name ?? "", memory: o.memory_gb ? String(o.memory_gb) : "", backend: o.backend ?? "vulkan" })),
  );
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const save = async () => {
    const overrides: HardwareOverride[] = [];
    for (const d of devices) {
      const value = parseGb(d.memory);
      if (value === "bad") return setError(`${d.name}: enter memory in GB`);
      if (value != null) overrides.push({ device_key: d.key, memory_gb: value });
    }
    for (const [index, d] of added.entries()) {
      const value = parseGb(d.memory);
      if (value === "bad" || value == null) return setError(`Added GPU ${index + 1}: enter its memory in GB`);
      overrides.push({
        device_key: `user:gpu${index + 1}`,
        added: true,
        memory_gb: value,
        name: d.name.trim() || `GPU ${index + 1}`,
        backend: d.backend,
        vendor: d.backend === "cuda" ? "nvidia" : d.backend === "rocm" ? "amd" : d.backend === "metal" ? "apple" : "other",
      });
    }
    const ramValue = parseGb(ram);
    if (ramValue === "bad") return setError("RAM: enter a size in GB");
    setError(null);
    setSaving(true);
    try {
      onSaved(await api.putHardwareOverrides(node.id, overrides, ramValue));
    } catch (e) {
      toast.show(friendly(e), "error");
      setSaving(false);
    }
  };

  return (
    <Dialog
      title="Edit hardware"
      onClose={onClose}
      width={560}
      actions={
        <>
          <Button variant="text" onClick={onClose}>
            Cancel
          </Button>
          <Button busy={saving} onClick={() => void save()}>
            Save
          </Button>
        </>
      }
    >
      <div className="stack-12">
        <p className="small muted">
          Correct what Lycosa detected. Leave a field empty to use the detected value. Values you set are marked "Set by you" in
          every estimate.
        </p>
        <TextField
          label={`System RAM (GB), detected ${gb(hw.detected_ram_gb)}`}
          value={ram}
          onChange={setRam}
          inputMode="decimal"
          placeholder={hw.detected_ram_gb != null ? String(hw.detected_ram_gb) : ""}
        />
        {devices.map((d, i) => (
          <TextField
            key={d.key}
            label={`${d.name} memory (GB), detected ${gb(d.detected)}`}
            value={d.memory}
            inputMode="decimal"
            placeholder={d.detected != null ? String(d.detected) : ""}
            onChange={(v) => setDevices(devices.map((x, j) => (j === i ? { ...x, memory: v } : x)))}
          />
        ))}
        {added.map((d, i) => (
          <div key={i} className="row top" style={{ gap: 8 }}>
            <div className="grow">
              <TextField label={`Added GPU ${i + 1} name`} value={d.name} onChange={(v) => setAdded(added.map((x, j) => (j === i ? { ...x, name: v } : x)))} />
            </div>
            <TextField
              label="Memory (GB)"
              value={d.memory}
              inputMode="decimal"
              onChange={(v) => setAdded(added.map((x, j) => (j === i ? { ...x, memory: v } : x)))}
            />
            <SelectField<HardwareDevice["backend"]>
              label="Backend"
              value={d.backend}
              onChange={(v) => setAdded(added.map((x, j) => (j === i ? { ...x, backend: v } : x)))}
              options={[
                { value: "cuda", label: "CUDA (NVIDIA)" },
                { value: "rocm", label: "ROCm (AMD)" },
                { value: "vulkan", label: "Vulkan" },
                { value: "metal", label: "Metal (Apple)" },
              ]}
            />
            <Button variant="text" aria-label={`Remove added GPU ${i + 1}`} onClick={() => setAdded(added.filter((_, j) => j !== i))}>
              Remove
            </Button>
          </div>
        ))}
        <div>
          <Button variant="outlined" onClick={() => setAdded([...added, { name: "", memory: "", backend: "cuda" }])}>
            Add a GPU Lycosa missed
          </Button>
        </div>
        {error && <p className="error-text small">{error}</p>}
      </div>
    </Dialog>
  );
}
