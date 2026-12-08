import type { ProviderInfo, RunSelection, UsagePool } from "./api/client";

const STORAGE_KEY = "groundly-run-selection";
const PROVIDER_ID_RE = /^[a-z0-9][a-z0-9_-]{0,31}$/;
const KNOWN_LABELS = new Map<string, string>([
  ["claude", "Claude Code"],
  ["codex", "Codex"],
  ["agy", "Antigravity"],
]);
const UNAVAILABLE_REASONS = new Map<string, string>([
  ["no_host", "Not installed on this machine"],
  ["incompatible_host", "Incompatible host or adapter"],
  ["unsupported_platform", "Unsupported platform (needs macOS or Linux)"],
  ["provider_unavailable", "Unavailable on this machine"],
]);
type Provider = RunSelection["provider"];
type Selection = Required<RunSelection>;
type Preferences = { active: Provider | null; byProvider: Map<Provider, Selection> };
type Storage = Pick<globalThis.Storage, "getItem" | "setItem">;

export const isProviderId = (id: unknown): id is Provider =>
  typeof id === "string" && PROVIDER_ID_RE.test(id);

function readPreferences(storage: Storage | undefined): Preferences {
  const preferences: Preferences = { active: null, byProvider: new Map() };
  try {
    const raw = storage?.getItem(STORAGE_KEY);
    if (!raw) return preferences;
    const stored: unknown = JSON.parse(raw);
    if (
      !stored ||
      typeof stored !== "object" ||
      Array.isArray(stored) ||
      !Object.hasOwn(stored, "version") ||
      (stored as { version?: unknown }).version !== 1
    ) {
      return preferences;
    }
    if (Object.hasOwn(stored, "byProvider")) {
      const rawByProvider = (stored as { byProvider?: unknown }).byProvider;
      if (rawByProvider && typeof rawByProvider === "object" && !Array.isArray(rawByProvider)) {
        for (const [id, pair] of Object.entries(rawByProvider)) {
          if (!isProviderId(id)) continue;
          if (!pair || typeof pair !== "object" || Array.isArray(pair)) continue;
          if (!Object.hasOwn(pair, "model") || !Object.hasOwn(pair, "effort")) continue;
          const { model, effort } = pair as { model: unknown; effort: unknown };
          if (
            (model === null || typeof model === "string") &&
            (effort === null || typeof effort === "string")
          ) {
            preferences.byProvider.set(id, { provider: id, model, effort });
          }
        }
      }
    }
    if (Object.hasOwn(stored, "active")) {
      const active = (stored as { active?: unknown }).active;
      if (isProviderId(active) && preferences.byProvider.has(active)) {
        preferences.active = active;
      }
    }
  } catch {
    // The current page can still use an agent when storage is blocked or corrupted.
  }
  return preferences;
}

export function providerLabel(id: string, provider?: ProviderInfo): string {
  const discovered = provider?.label?.trim();
  if (discovered) return discovered;
  const known = KNOWN_LABELS.get(id);
  if (known) return known;
  return isProviderId(id) ? id : "Unknown provider";
}

export function unavailableReason(reason: string | null | undefined): string {
  if (!reason) return "Unavailable";
  return UNAVAILABLE_REASONS.get(reason) ?? reason;
}

export function unavailableDetail(provider: ProviderInfo): string {
  const detail = provider.detail?.trim();
  if (detail) return detail;
  return unavailableReason(provider.reason);
}

export const effortLabel = (effort: string | null | undefined): string =>
  effort ? effort.charAt(0).toUpperCase() + effort.slice(1) : "Default";

export function selectionLabel(selection: RunSelection, provider?: ProviderInfo): string {
  const model = provider?.models?.find((entry) => entry.id === selection.model);
  return [
    providerLabel(selection.provider, provider),
    model?.label?.trim() || (selection.model ? selection.model : "Provider default"),
    effortLabel(selection.effort),
  ].join(" · ");
}

export function poolForModel(
  provider: ProviderInfo | undefined,
  modelId: string | null,
): UsagePool | null {
  const usage = provider?.usage;
  if (!provider || !usage || usage.pools.length === 0) return null;
  if (usage.pools.length === 1) return usage.pools[0] ?? null;
  const targetId = modelId ?? provider.default_model ?? null;
  if (!targetId) return null;
  const modelInfo = provider.models?.find((entry) => entry.id === targetId);
  const rawLabel = modelInfo?.label?.trim() ? modelInfo.label : targetId;
  const needle = rawLabel.trim().toLowerCase();
  for (const pool of usage.pools) {
    if (pool.model_labels?.some((lbl) => lbl.trim().toLowerCase() === needle)) {
      return pool;
    }
  }
  if (needle.includes("gemini")) {
    return usage.pools.find((pool) => pool.id === "gemini") ?? null;
  }
  if (needle.includes("claude") || needle.includes("gpt")) {
    return usage.pools.find((pool) => pool.id === "claude_gpt") ?? null;
  }
  return null;
}

export function activeExhaustedPool(
  provider: ProviderInfo | undefined,
  modelId: string | null,
): UsagePool | null {
  const usage = provider?.usage;
  if (!provider || !usage || usage.pools.length === 0) return null;
  const matched = poolForModel(provider, modelId);
  if (matched) return matched.exhausted ? matched : null;
  if (usage.exhausted) return usage.pools.find((pool) => pool.exhausted) ?? null;
  return null;
}

export function formatResetTime(target: {
  resets_at?: string | null;
  resets_label?: string | null;
}): string | null {
  const iso = target.resets_at?.trim();
  if (iso) {
    const parsed = new Date(iso);
    if (!Number.isNaN(parsed.getTime())) {
      const now = new Date();
      const timeText = new Intl.DateTimeFormat([], {
        hour: "2-digit",
        minute: "2-digit",
        hour12: false,
      }).format(parsed);
      if (parsed.toDateString() === now.toDateString()) {
        return timeText;
      }
      const dateText = new Intl.DateTimeFormat("en", {
        month: "short",
        day: "numeric",
      }).format(parsed);
      return `${dateText}, ${timeText}`;
    }
  }
  const label = target.resets_label?.trim();
  return label || null;
}

export function createRunSelectionStore(storage?: Storage) {
  const saved = readPreferences(storage);
  let configured = $state(saved.active !== null);
  let current = $state<Selection | null>(
    saved.active ? (saved.byProvider.get(saved.active) ?? null) : null,
  );

  function selectProvider(provider: Provider) {
    if (!isProviderId(provider)) return;
    if (current?.provider !== provider) {
      current = saved.byProvider.get(provider) ?? { provider, model: null, effort: null };
    }
  }

  function selectModel(model: string | null, efforts: readonly string[]) {
    if (current) {
      const effort = current.effort && efforts.includes(current.effort) ? current.effort : null;
      current = { ...current, model, effort };
    }
  }

  function selectEffort(effort: string | null) {
    if (current) current = { ...current, effort };
  }

  function issue(providers: readonly ProviderInfo[]): string | null {
    if (!current) return "choose_provider";
    if (!isProviderId(current.provider)) return "provider_unavailable";
    const provider = providers.find((entry) => entry.id === current?.provider);
    if (!provider || !provider.available) return "provider_unavailable";
    if (current.model === null && current.effort === null) {
      if (provider.supports_default_model) {
        return activeExhaustedPool(provider, null) ? "quota_exhausted" : null;
      }
      return provider.models === null ? "catalog_unavailable" : "invalid_selection";
    }
    if (provider.models === null) return "catalog_unavailable";
    if (current.model === null && !provider.supports_default_model) return "invalid_selection";
    const targetModelId = current.model ?? provider.default_model;
    if (!targetModelId) return "invalid_selection";
    const model = provider.models.find((entry) => entry.id === targetModelId);
    if (!model || (current.effort !== null && !model.efforts.includes(current.effort))) {
      return "invalid_selection";
    }
    return activeExhaustedPool(provider, current.model) ? "quota_exhausted" : null;
  }

  function rememberLaunch(selection: RunSelection) {
    if (!isProviderId(selection.provider)) return;
    const accepted: Selection = {
      provider: selection.provider,
      model: selection.model ?? null,
      effort: selection.effort ?? null,
    };
    saved.active = accepted.provider;
    saved.byProvider.set(accepted.provider, accepted);
    current ??= accepted;
    configured = true;
    try {
      const serializedByProvider = Object.create(null) as Record<string, Selection>;
      for (const [id, value] of saved.byProvider.entries()) {
        Object.defineProperty(serializedByProvider, id, {
          value,
          enumerable: true,
          configurable: true,
          writable: true,
        });
      }
      storage?.setItem(
        STORAGE_KEY,
        JSON.stringify({ version: 1, active: saved.active, byProvider: serializedByProvider }),
      );
    } catch {
      // The preference remains available in this tab.
    }
  }

  return {
    get current() {
      return current;
    },
    get configured() {
      return configured;
    },
    selectProvider,
    selectModel,
    selectEffort,
    issue,
    rememberLaunch,
  };
}

function browserStorage(): Storage | undefined {
  try {
    return typeof window === "undefined" ? undefined : window.localStorage;
  } catch {
    return undefined;
  }
}

export const runSelection = createRunSelectionStore(browserStorage());
