import {useDiskBlocked} from './repository';
import React, { useState } from 'react';
import { Disclosure } from './Disclosure';
import { providerNames, type ModelCatalog, type ProviderSummary } from './ModelSettings';
import { Select } from './Select';

type Props = {
  catalog: ModelCatalog;
  disabled?: boolean;
  onRefresh: () => Promise<void>;
  onMessage: (msg: string) => void;
};

async function catalogApi(path: string, method: 'POST' | 'DELETE', body?: unknown) {
  const response = await fetch('/v1/model-catalog' + path, {
    method,
    headers: {
      'Content-Type': 'application/json',
      'X-SDLC-Client': 'local-demo',
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof payload.detail === 'string' ? payload.detail : 'Model catalog request failed');
  }
  return payload;
}

export function ModelProviders({ catalog, disabled = false, onRefresh, onMessage }: Props) {
  const diskBlocked = useDiskBlocked();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [discovered, setDiscovered] = useState<{ key: string; label: string; models: string[] } | null>(null);

  const [newProvider, setNewProvider] = useState<'openai' | 'anthropic' | 'gemini' | 'openai_compatible'>('anthropic');
  const [newModel, setNewModel] = useState('');
  const [newEffort, setNewEffort] = useState('');
  const [newEndpointId, setNewEndpointId] = useState('');

  const [epId, setEpId] = useState('');
  const [epName, setEpName] = useState('');
  const [epUrl, setEpUrl] = useState('');
  const [epAuth, setEpAuth] = useState(true);

  const [smokeModelId, setSmokeModelId] = useState('');
  const [smokeConsent, setSmokeConsent] = useState(false);

  const endpoints = catalog.endpoints ?? [];
  const customModels = catalog.custom_models ?? [];
  const providers: ProviderSummary[] = catalog.providers ?? [
    { id: 'openai', label: providerNames.openai, configured: catalog.options.some((o) => o.provider === 'openai' && o.available) },
    { id: 'anthropic', label: providerNames.anthropic, configured: catalog.options.some((o) => o.provider === 'anthropic' && o.available) },
    { id: 'gemini', label: providerNames.gemini, configured: catalog.options.some((o) => o.provider === 'gemini' && o.available) },
  ];

  async function discover(p: ProviderSummary) {
    setBusy(true);
    setError('');
    try {
      const result = await catalogApi('/probe', 'POST', {
        action: 'discover',
        provider: p.id,
        ...(p.endpoint_id ? { endpoint_id: p.endpoint_id } : {}),
      });
      const list = Array.isArray(result.models) ? result.models : [];
      setDiscovered({
        key: p.endpoint_id ? `${p.id}:${p.endpoint_id}` : p.id,
        label: p.label,
        models: list,
      });
      onMessage(`Discovered ${list.length} model(s) from ${p.label} (0 tokens).`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function addModel(provider: string, model: string, effort?: string, endpointId?: string) {
    setBusy(true);
    setError('');
    try {
      await catalogApi('/models', 'POST', {
        provider,
        model: model.trim(),
        ...(provider === 'openai' && effort ? { reasoning_effort: effort } : {}),
        ...(provider === 'openai_compatible' && endpointId ? { endpoint_id: endpointId } : {}),
      });
      setNewModel('');
      setNewEffort('');
      await onRefresh();
      onMessage(`Added ${model.trim()} to approved models.`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function removeModel(id: string) {
    setBusy(true);
    setError('');
    try {
      await catalogApi(`/models/${encodeURIComponent(id)}`, 'DELETE');
      await onRefresh();
      onMessage('Removed custom model from catalog.');
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function saveEndpoint(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError('');
    try {
      await catalogApi('/endpoints', 'POST', {
        id: epId.trim(),
        display_name: epName.trim(),
        base_url: epUrl.trim(),
        auth_required: epAuth,
      });
      const savedId = epId.trim();
      setEpId('');
      setEpName('');
      setEpUrl('');
      setEpAuth(true);
      setNewProvider('openai_compatible');
      setNewEndpointId(savedId);
      await onRefresh();
      onMessage(`Saved OpenAI-compatible endpoint ${savedId}.`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function removeEndpoint(id: string) {
    setBusy(true);
    setError('');
    try {
      await catalogApi(`/endpoints/${encodeURIComponent(id)}`, 'DELETE');
      await onRefresh();
      onMessage(`Removed endpoint ${id}.`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function runSmoke() {
    const option = catalog.options.find((o) => o.id === smokeModelId);
    if (!option || !smokeConsent) return;
    setBusy(true);
    setError('');
    try {
      const result = await catalogApi('/probe', 'POST', {
        action: 'json_smoke',
        provider: option.provider,
        model: option.model,
        ...(option.endpoint_id ? { endpoint_id: option.endpoint_id } : {}),
        ...(option.reasoning_effort ? { reasoning_effort: option.reasoning_effort } : {}),
        confirmed: true,
      });
      setSmokeConsent(false);
      onMessage(result.message || `JSON compatibility verified for ${option.model}.`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }

  const availableOptions = catalog.options.filter((o) => o.available);

  return (
    <div className="provider-manager">
      <h3>Provider keys &amp; model discovery</h3>
      <p className="helper">
        Keys are configured on the host (<code>uv run python scripts/configure_models.py</code>) and read by the worker without entering the browser or restarting containers.
      </p>
      {error && (
        <p className="error" role="alert">
          {error}
        </p>
      )}
      <div className="provider-cards">
        {providers.map((p) => {
          const cardKey = p.endpoint_id ? `${p.id}:${p.endpoint_id}` : p.id;
          return (
            <article key={cardKey} className="provider-card">
              <div className="provider-card-head">
                <strong>{p.label}</strong>
                <span className={p.configured ? 'provider-pill ready' : 'provider-pill'}>
                  {p.configured ? 'Key ready' : 'Not configured'}
                </span>
              </div>
              {p.base_url && <small className="helper">{p.base_url}</small>}
              <div className="actions">
                <button
                  type="button"
                  disabled={disabled || busy || !p.configured}
                  onClick={() => void discover(p)}
                >
                  Discover models (free)
                </button>
                {p.endpoint_id && (
                  <button type="button" disabled={disabled || busy} onClick={() => void removeEndpoint(p.endpoint_id!)}>
                    Remove
                  </button>
                )}
              </div>
            </article>
          );
        })}
      </div>

      {discovered && (
        <div className="panel discovered-models">
          <div className="section-title">
            <h3>Available from {discovered.label}</h3>
            <button type="button" onClick={() => setDiscovered(null)}>
              Close list
            </button>
          </div>
          {discovered.models.length === 0 ? (
            <p className="helper">No models returned by this provider.</p>
          ) : (
            <div className="discovered-grid">
              {discovered.models.slice(0, 24).map((m) => {
                const [prov, ep] = discovered.key.includes(':') ? discovered.key.split(':', 2) : [discovered.key, undefined];
                const already = catalog.options.some((o) => o.provider === prov && o.model === m && o.endpoint_id === ep);
                return (
                  <div key={m} className="discovered-item">
                    <code>{m}</code>
                    <button
                      type="button"
                      disabled={disabled || busy || already}
                      onClick={() => void addModel(prov, m, undefined, ep)}
                    >
                      {already ? 'In catalog' : '+ Add'}
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      )}

      <Disclosure title="Add custom model ID (Claude, Gemini, OpenAI, or OpenAI-compatible)">
        <div className="form-row">
          <label>
            Custom model provider
            <Select
              aria-label="Custom model provider"
              value={newProvider}
              onChange={(e) => setNewProvider(e.target.value as typeof newProvider)}
              disabled={disabled || busy}
            >
              <option value="anthropic">Anthropic (Claude)</option>
              <option value="openai">OpenAI</option>
              <option value="gemini">Google Gemini</option>
              <option value="openai_compatible">OpenAI-Compatible</option>
            </Select>
          </label>
          <label>
            Model ID
            <input
              aria-label="Custom model ID"
              value={newModel}
              onChange={(e) => setNewModel(e.target.value)}
              placeholder="e.g. claude-sonnet-4-6, gemini-2.5-pro, qwen2.5-coder:32b"
              disabled={disabled || busy}
            />
          </label>
        </div>
        {newProvider === 'openai' && (
          <label>
            Reasoning effort (optional)
            <Select
              aria-label="Custom model reasoning effort"
              value={newEffort}
              onChange={(e) => setNewEffort(e.target.value)}
              disabled={disabled || busy}
            >
              <option value="">Default</option>
              <option value="low">low</option>
              <option value="medium">medium</option>
              <option value="high">high</option>
            </Select>
          </label>
        )}
        {newProvider === 'openai_compatible' && (
          <label>
            Registered endpoint
            <Select
              aria-label="Custom model endpoint"
              value={newEndpointId}
              onChange={(e) => setNewEndpointId(e.target.value)}
              disabled={disabled || busy}
            >
              <option value="">Choose registered endpoint</option>
              {endpoints.map((ep) => (
                <option key={ep.id} value={ep.id}>
                  {ep.display_name} ({ep.id})
                </option>
              ))}
            </Select>
          </label>
        )}
        <div className="actions">
          <button
            type="button"
            disabled={disabled || busy || !newModel.trim() || (newProvider === 'openai_compatible' && !newEndpointId)}
            onClick={() => void addModel(newProvider, newModel, newEffort || undefined, newEndpointId || undefined)}
          >
            Add model to catalog
          </button>
        </div>
        {customModels.length > 0 && (
          <ul className="custom-model-list">
            {customModels.map((cm) => (
              <li key={cm.id}>
                <span>
                  <strong>{providerNames[cm.provider] ?? cm.provider}</strong> · <code>{cm.model}</code>
                  {cm.endpoint_id ? ` (${cm.endpoint_id})` : ''}
                </span>
                <button type="button" disabled={disabled || busy} onClick={() => void removeModel(cm.id)}>
                  Remove
                </button>
              </li>
            ))}
          </ul>
        )}
      </Disclosure>

      <Disclosure title="Custom OpenAI-compatible endpoints (Ollama, OpenRouter, vLLM, Groq)">
        <p className="helper">
          Remote endpoints must use <code>https://</code>. Local loopback URLs such as <code>http://host.docker.internal:11434/v1</code> or <code>http://127.0.0.1:11434/v1</code> are allowed for local runtimes.
        </p>
        <p className="helper">Choose a template, confirm the URL and save. Then discover models, add one to the catalog and test JSON compatibility before a live run.</p>
        <div className="actions">{[
          {name:"Ollama",id:"ollama",url:"http://host.docker.internal:11434/v1",auth:false},
          {name:"OpenRouter",id:"openrouter",url:"https://openrouter.ai/api/v1",auth:true},
          {name:"vLLM",id:"vllm",url:"http://host.docker.internal:8000/v1",auth:true},
          {name:"Custom",id:"",url:"",auth:true}
        ].map(t=><button key={t.name} disabled={disabled||busy} type="button" onClick={()=>{setEpId(t.id);setEpName(t.id?t.name:"");setEpUrl(t.url);setEpAuth(t.auth);}}>{t.name} template</button>)}</div>
        <form onSubmit={saveEndpoint}>
          <div className="form-row">
            <label>
              Endpoint ID
              <input
                aria-label="Endpoint ID"
                value={epId}
                onChange={(e) => setEpId(e.target.value)}
                placeholder="e.g. ollama or openrouter"
                pattern="^[a-z0-9][a-z0-9_-]*$"
                required
                disabled={disabled || busy}
              />
            </label>
            <label>
              Display name
              <input
                aria-label="Endpoint display name"
                value={epName}
                onChange={(e) => setEpName(e.target.value)}
                placeholder="e.g. Local Ollama"
                required
                disabled={disabled || busy}
              />
            </label>
          </div>
          <label>
            Base URL
            <input
              aria-label="Endpoint base URL"
              value={epUrl}
              onChange={(e) => setEpUrl(e.target.value)}
              placeholder="https://openrouter.ai/api/v1 or http://host.docker.internal:11434/v1"
              required
              disabled={disabled || busy}
            />
          </label>
          <label className="approval-confirm">
            <input
              type="checkbox"
              checked={epAuth}
              onChange={(e) => setEpAuth(e.target.checked)}
              disabled={disabled || busy}
            />
            Require an API key slot (uncheck for unauthenticated local Ollama)
          </label>
          <p className="helper">{epAuth ? <>Configure the endpoint key on the host{epId.trim()&&<> in <code>LIVE_COMPAT_{epId.trim().toUpperCase().replace(/[^A-Z0-9]+/g,"_").replace(/_+$/,"")}_API_KEY</code></>}.</> : "No API key will be sent to this endpoint."}</p>
          <button type="submit" disabled={disabled || busy || !epId.trim() || !epName.trim() || !epUrl.trim()}>
            Save endpoint
          </button>
        </form>
      </Disclosure>

      <Disclosure title="Test model JSON compatibility (1 paid call)">
        <p className="helper">
          Sends a ~50-token JSON ping on the worker to verify the selected model returns strict JSON before starting a multi-call SDLC run.
        </p>
        <label>
          Model to test
          <Select
            aria-label="Model to test"
            value={smokeModelId}
            onChange={(e) => setSmokeModelId(e.target.value)}
            disabled={disabled || busy}
          >
            <option value="">Choose an available model</option>
            {availableOptions.map((o) => (
              <option key={o.id} value={o.id}>
                {providerNames[o.provider] ?? o.provider} · {o.model}
                {o.endpoint_name ? ` (${o.endpoint_name})` : ''}
              </option>
            ))}
          </Select>
        </label>
        <label className="approval-confirm">
          <input
            type="checkbox"
            checked={smokeConsent}
            onChange={(e) => setSmokeConsent(e.target.checked)}
            disabled={disabled || busy || !smokeModelId}
          />
          I authorize one short probe call using the selected model.
        </label>
        <button
          type="button"
          disabled={diskBlocked || disabled || busy || !smokeModelId || !smokeConsent}
          onClick={() => void runSmoke()}
        >
          Test JSON compatibility
        </button>
      </Disclosure>
    </div>
  );
}
