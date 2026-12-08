import React, { useEffect, useMemo, useRef, useState } from 'react';

type WorkspaceItem = { id: string; title: string; subtitle: string };
type RunItem = { id: string; title: string; state: string; mode?: string };

type Entry = {
  key: string;
  group: 'Workspaces' | 'Quick actions' | 'Workflow runs';
  label: string;
  meta: string;
  run: () => void;
};

type Props = {
  open: boolean;
  onClose: () => void;
  workspaces: WorkspaceItem[];
  runs: RunItem[];
  theme: 'light' | 'dark';
  onNavigate: (id: string) => void;
  onSelectRun: (id: string) => void;
  onNewSimulation: () => void;
  onNewLive: () => void;
  onToggleTheme: () => void;
  onOpenGuide: () => void;
};

export function CommandPalette({
  open,
  onClose,
  workspaces,
  runs,
  theme,
  onNavigate,
  onSelectRun,
  onNewSimulation,
  onNewLive,
  onToggleTheme,
  onOpenGuide,
}: Props) {
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const inputRef = useRef<HTMLInputElement>(null);
  const previousFocus = useRef<HTMLElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onWinKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onClose();
      }
    };
    window.addEventListener('keydown', onWinKey);
    return () => window.removeEventListener('keydown', onWinKey);
  }, [open, onClose]);

  useEffect(() => {
    if (open) {
      previousFocus.current = document.activeElement as HTMLElement | null;
      setQuery('');
      setActiveIndex(0);
      requestAnimationFrame(() => inputRef.current?.focus());
    } else if (previousFocus.current && typeof previousFocus.current.focus === 'function') {
      previousFocus.current.focus();
      previousFocus.current = null;
    }
  }, [open]);

  const entries = useMemo<Entry[]>(() => {
    const q = query.trim().toLowerCase();
    const match = (text: string) => !q || text.toLowerCase().includes(q);

    const workspaceEntries: Entry[] = workspaces
      .filter((w) => match(`${w.title} ${w.subtitle} ${w.id}`))
      .map((w) => ({
        key: `ws:${w.id}`,
        group: 'Workspaces',
        label: w.title,
        meta: w.subtitle,
        run: () => {
          onNavigate(w.id);
          onClose();
        },
      }));

    const actionEntries: Entry[] = [
      {
        key: 'act:sim',
        group: 'Quick actions' as const,
        label: 'New simulation',
        meta: 'Free fixture run — no model charges',
        run: () => {
          onNewSimulation();
          onClose();
        },
      },
      {
        key: 'act:live',
        group: 'Quick actions' as const,
        label: 'New live pilot run',
        meta: 'Start a real repository requirement',
        run: () => {
          onNewLive();
          onClose();
        },
      },
      {
        key: 'act:theme',
        group: 'Quick actions' as const,
        label: theme === 'light' ? 'Switch to dark theme' : 'Switch to light theme',
        meta: 'Appearance preference',
        run: () => {
          onToggleTheme();
          onClose();
        },
      },
      {
        key: 'act:guide',
        group: 'Quick actions' as const,
        label: 'Open Quick start guide',
        meta: 'First-time walkthrough and readiness',
        run: () => {
          onOpenGuide();
          onClose();
        },
      },
    ].filter((a) => match(`${a.label} ${a.meta}`));

    const runEntries: Entry[] = runs
      .filter((r) => match(`${r.title} ${r.state} ${r.id}`))
      .slice(0, 8)
      .map((r) => ({
        key: `run:${r.id}`,
        group: 'Workflow runs',
        label: r.title,
        meta: `${r.mode === 'live' ? 'LIVE' : 'SIMULATION'} · ${r.state.replaceAll('_', ' ')}`,
        run: () => {
          onSelectRun(r.id);
          onClose();
        },
      }));

    return [...workspaceEntries, ...actionEntries, ...runEntries];
  }, [query, workspaces, runs, theme, onNavigate, onSelectRun, onNewSimulation, onNewLive, onToggleTheme, onOpenGuide, onClose]);

  useEffect(() => {
    setActiveIndex(0);
  }, [query]);

  if (!open) return null;

  const safeIndex = entries.length ? Math.min(activeIndex, entries.length - 1) : -1;

  function onKeyDown(e: React.KeyboardEvent) {
    if (e.key === 'Escape') {
      e.preventDefault();
      onClose();
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      if (entries.length) setActiveIndex((i) => (i + 1) % entries.length);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      if (entries.length) setActiveIndex((i) => (i - 1 + entries.length) % entries.length);
    } else if (e.key === 'Enter' && safeIndex >= 0 && entries[safeIndex]) {
      e.preventDefault();
      entries[safeIndex].run();
    }
  }

  let currentGroup = '';

  return (
    <div
      className="palette-backdrop"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
      onKeyDown={onKeyDown}
    >
      <div className="palette-dialog panel" role="dialog" aria-modal="true" aria-label="Quick switcher">
        <div className="palette-header">
          <input
            ref={inputRef}
            autoFocus
            type="search"
            className="palette-input"
            aria-label="Search workspaces, actions, and runs"
            placeholder="Jump to a workspace, run, or action…"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
          <button type="button" onClick={onClose}>
            Esc
          </button>
        </div>
        <div className="palette-list" role="listbox" aria-label="Quick switcher results">
          {entries.length === 0 ? (
            <p className="helper">No matching workspaces, actions, or runs.</p>
          ) : (
            entries.map((entry, idx) => {
              const showGroup = entry.group !== currentGroup;
              currentGroup = entry.group;
              return (
                <React.Fragment key={entry.key}>
                  {showGroup && <div className="palette-group">{entry.group}</div>}
                  <button
                    type="button"
                    role="option"
                    aria-selected={idx === safeIndex}
                    className={'palette-item' + (idx === safeIndex ? ' active' : '')}
                    onMouseEnter={() => setActiveIndex(idx)}
                    onClick={entry.run}
                  >
                    <strong>{entry.label}</strong>
                    <span>{entry.meta}</span>
                  </button>
                </React.Fragment>
              );
            })
          )}
        </div>
      </div>
    </div>
  );
}
