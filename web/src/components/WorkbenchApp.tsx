"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { EvidenceDiffView, StatusPill } from "@/components/EvidenceDiffView";
import { HelpModal } from "@/components/HelpModal";
import {
  DEMO_PERSONAS,
  INITIAL_AUDIT_EVENTS,
  INITIAL_CASES,
  TENANTS,
  formatCurrencyBRL,
  parseScaledDecimal,
  requiresDualControl,
} from "@/lib/demoData";
import { AuditEventItem, OperationalCase, WritebackStatus } from "@/lib/types";

interface CoalescedWritebackEvent {
  caseId: string;
  nextStatus: WritebackStatus;
}

function pseudoSha256(seed: string): string {
  let h = 2166136261;
  for (let i = 0; i < seed.length; i += 1) {
    h ^= seed.charCodeAt(i);
    h = Math.imul(h, 16777619);
  }
  return (h >>> 0).toString(16).padStart(8, "0").repeat(8);
}

export function WorkbenchApp() {
  const [tenantId, setTenantId] = useState<string>(TENANTS[0].id);
  const [personaId, setPersonaId] = useState<string>(DEMO_PERSONAS[0].id);
  const [cases, setCases] = useState<OperationalCase[]>(INITIAL_CASES);
  const [auditEvents, setAuditEvents] = useState<AuditEventItem[]>(INITIAL_AUDIT_EVENTS);
  const [activeTab, setActiveTab] = useState<"queue" | "audit">("queue");
  const [showDiff, setShowDiff] = useState<boolean>(true);
  const [helpOpen, setHelpOpen] = useState<boolean>(false);
  const [lightMode, setLightMode] = useState<boolean>(false);
  const [feedback, setFeedback] = useState<string>("Pronto para triagem via teclado (? para ajuda).");

  const persona = useMemo(
    () => DEMO_PERSONAS.find((p) => p.id === personaId) ?? DEMO_PERSONAS[0],
    [personaId],
  );

  const tenantCases = useMemo(() => {
    return cases
      .filter((c) => c.tenantId === tenantId)
      .sort((a, b) => {
        if (a.slaRemainingMinutes !== b.slaRemainingMinutes) {
          return a.slaRemainingMinutes - b.slaRemainingMinutes;
        }
        return parseScaledDecimal(b.financialImpact) > parseScaledDecimal(a.financialImpact) ? 1 : -1;
      });
  }, [cases, tenantId]);

  const [selectedId, setSelectedId] = useState<string>(INITIAL_CASES[0].id);
  const selectedCase = useMemo(
    () => tenantCases.find((c) => c.id === selectedId) ?? tenantCases[0] ?? null,
    [tenantCases, selectedId],
  );

  // POP_T_186 80ms coalescing buffer for live writeback status progression
  const queuedEventsRef = useRef<CoalescedWritebackEvent[]>([]);
  const flushTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);

  const flushWritebackQueue = useCallback(() => {
    if (flushTimerRef.current) {
      clearTimeout(flushTimerRef.current);
      flushTimerRef.current = null;
    }
    if (queuedEventsRef.current.length === 0) return;
    const batch = queuedEventsRef.current.splice(0, queuedEventsRef.current.length);
    setCases((prev) =>
      prev.map((item) => {
        const hit = batch.find((e) => e.caseId === item.id);
        return hit ? { ...item, status: hit.nextStatus } : item;
      }),
    );
  }, []);

  const scheduleWritebackEvent = useCallback(
    (evt: CoalescedWritebackEvent) => {
      queuedEventsRef.current.push(evt);
      if (!flushTimerRef.current) {
        flushTimerRef.current = setTimeout(flushWritebackQueue, 80);
      }
    },
    [flushWritebackQueue],
  );

  useEffect(() => {
    return () => {
      if (flushTimerRef.current) clearTimeout(flushTimerRef.current);
    };
  }, []);

  const appendAudit = useCallback((tid: string, entityId: string, eventType: string, actorSub: string) => {
    setAuditEvents((prev) => {
      const tenantChain = prev.filter((e) => e.tenantId === tid);
      const prevHash = tenantChain.at(-1)?.eventHash ?? "0".repeat(64);
      const createdAt = new Date().toISOString();
      const eventHash = pseudoSha256(`${prevHash}:${tid}:${entityId}:${eventType}:${actorSub}:${createdAt}`);
      return [...prev, { id: `evt-${prev.length + 1}`, tenantId: tid, entityId, eventType, actorSub, prevHash, eventHash, createdAt }];
    });
  }, []);

  const handleApprove = useCallback(() => {
    if (!selectedCase) return;
    if (persona.role !== "approver" && persona.role !== "tenant_admin") {
      setFeedback(`Acesso negado (RBAC 403): papel '${persona.role}' não pode aprovar writebacks.`);
      return;
    }
    if (selectedCase.status === "dispatched_erp" || selectedCase.status === "rejected") {
      setFeedback("Caso já encerrado para decisão.");
      return;
    }

    const dual = requiresDualControl(selectedCase.financialImpact);
    if (dual && selectedCase.creatorSub === persona.sub) {
      setFeedback("Bloqueio Four-Eyes: criador não pode aprovar ação >= R$ 10.000,00.");
      return;
    }

    if (dual && selectedCase.status === "proposed") {
      setCases((prev) =>
        prev.map((c) =>
          c.id === selectedCase.id
            ? { ...c, status: "pending_second_approval", firstApproverSub: persona.sub, version: c.version + 1 }
            : c,
        ),
      );
      appendAudit(selectedCase.tenantId, selectedCase.id, "action.first_approved", persona.sub);
      setFeedback("1ª alçada registrada. Aguardando 2º aprovador distinto (Four-Eyes).");
      return;
    }

    if (dual && selectedCase.status === "pending_second_approval" && selectedCase.firstApproverSub === persona.sub) {
      setFeedback("Bloqueio Four-Eyes: 2º aprovador deve ser distinto do 1º aprovador.");
      return;
    }

    setCases((prev) =>
      prev.map((c) =>
        c.id === selectedCase.id
          ? {
              ...c,
              status: "queued_outbox",
              firstApproverSub: c.firstApproverSub ?? persona.sub,
              secondApproverSub: dual ? persona.sub : c.secondApproverSub,
              version: c.version + 1,
            }
          : c,
      ),
    );
    appendAudit(selectedCase.tenantId, selectedCase.id, "action.approved", persona.sub);
    setFeedback("Writeback gravado na Outbox ACID. Despachando para ERP...");
    setTimeout(() => scheduleWritebackEvent({ caseId: selectedCase.id, nextStatus: "dispatched_erp" }), 120);
  }, [appendAudit, persona, scheduleWritebackEvent, selectedCase]);

  const handleReject = useCallback(() => {
    if (!selectedCase) return;
    if (persona.role !== "approver" && persona.role !== "tenant_admin") {
      setFeedback(`Acesso negado (RBAC 403): papel '${persona.role}' não pode rejeitar ações.`);
      return;
    }
    setCases((prev) =>
      prev.map((c) =>
        c.id === selectedCase.id
          ? { ...c, status: "rejected", version: c.version + 1, rejectionReason: "Rejeitado na triagem." }
          : c,
      ),
    );
    appendAudit(selectedCase.tenantId, selectedCase.id, "action.rejected", persona.sub);
    setFeedback(`Caso ${selectedCase.externalRef} rejeitado e registrado na trilha SHA-256.`);
  }, [appendAudit, persona, selectedCase]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement | null)?.tagName;
      if (tag === "INPUT" || tag === "SELECT" || tag === "TEXTAREA") return;
      if (e.key === "?") {
        e.preventDefault();
        setHelpOpen((prev) => !prev);
      } else if (helpOpen) {
        return;
      } else if (e.key === "j" && tenantCases.length > 0) {
        e.preventDefault();
        const idx = tenantCases.findIndex((c) => c.id === selectedCase?.id);
        setSelectedId(tenantCases[Math.min(idx + 1, tenantCases.length - 1)].id);
      } else if (e.key === "k" && tenantCases.length > 0) {
        e.preventDefault();
        const idx = tenantCases.findIndex((c) => c.id === selectedCase?.id);
        setSelectedId(tenantCases[Math.max(idx - 1, 0)].id);
      } else if (e.key === "a") {
        e.preventDefault();
        handleApprove();
      } else if (e.key === "r") {
        e.preventDefault();
        handleReject();
      } else if (e.key === "e") {
        e.preventDefault();
        setShowDiff((prev) => !prev);
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [handleApprove, handleReject, helpOpen, selectedCase, tenantCases]);

  const shellClass = lightMode ? "bg-slate-50 text-slate-900" : "bg-slate-950 text-slate-100";
  const cardClass = lightMode ? "bg-white border-slate-300" : "bg-slate-900 border-slate-700";
  const mutedClass = lightMode ? "text-slate-700" : "text-slate-300";
  const tenantAudit = auditEvents.filter((e) => e.tenantId === tenantId);

  return (
    <div className={`min-h-screen flex flex-col ${shellClass}`}>
      <header className="border-b border-slate-700/60 px-4 py-3">
        <div className="mx-auto grid max-w-7xl grid-cols-1 items-center gap-3 md:grid-cols-[auto_1fr_auto]">
          <div className="flex items-center gap-2">
            <h1 className="text-lg font-bold tracking-tight">FDE Ops Workbench</h1>
            <span className="rounded border border-sky-500 bg-sky-900/80 px-2 py-0.5 text-xs font-semibold text-sky-100">
              LOCAL_DEMO OIDC
            </span>
          </div>

          <nav aria-label="Seções do workbench" className="flex items-center gap-2 md:justify-self-center">
            <button
              type="button"
              onClick={() => setActiveTab("queue")}
              aria-pressed={activeTab === "queue"}
              className={`rounded-md px-3 py-1.5 text-sm font-semibold ${
                activeTab === "queue" ? "bg-sky-700 text-white" : "border border-slate-600 hover:bg-slate-800 hover:text-white"
              }`}
            >
              Fila SLA ({tenantCases.length})
            </button>
            <button
              type="button"
              onClick={() => setActiveTab("audit")}
              aria-pressed={activeTab === "audit"}
              className={`rounded-md px-3 py-1.5 text-sm font-semibold ${
                activeTab === "audit" ? "bg-sky-700 text-white" : "border border-slate-600 hover:bg-slate-800 hover:text-white"
              }`}
            >
              Auditoria SHA-256 ({tenantAudit.length})
            </button>
          </nav>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setLightMode((prev) => !prev)}
              aria-label={lightMode ? "Ativar modo escuro" : "Ativar modo claro"}
              className="rounded-md border border-slate-500 px-2.5 py-1.5 text-xs font-semibold hover:bg-slate-800 hover:text-white"
            >
              {lightMode ? "🌙 Escuro" : "☀️ Claro"}
            </button>
            <button
              type="button"
              onClick={() => setHelpOpen(true)}
              aria-label="Ajuda e atalhos de teclado"
              className="rounded-md border border-slate-500 px-2.5 py-1.5 text-xs font-bold hover:bg-slate-800 hover:text-white"
            >
              ?
            </button>
          </div>
        </div>
      </header>

      <main id="main-content" className="mx-auto w-full max-w-7xl flex-1 space-y-4 p-4">
        <section aria-label="Contexto OIDC de demonstração" className={`rounded-lg border p-3 ${cardClass}`}>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <div>
              <label htmlFor="tenant-select" className={`block text-xs font-semibold ${mutedClass}`}>
                Tenant Isolado (PostgreSQL RLS)
              </label>
              <select
                id="tenant-select"
                value={tenantId}
                onChange={(e) => setTenantId(e.target.value)}
                className={`mt-1 w-full rounded border px-2.5 py-1.5 text-sm ${cardClass}`}
              >
                {TENANTS.map((t) => (
                  <option key={t.id} value={t.id}>{t.name}</option>
                ))}
              </select>
            </div>
            <div>
              <label htmlFor="persona-select" className={`block text-xs font-semibold ${mutedClass}`}>
                Identidade OIDC / Papel RBAC
              </label>
              <select
                id="persona-select"
                value={personaId}
                onChange={(e) => setPersonaId(e.target.value)}
                className={`mt-1 w-full rounded border px-2.5 py-1.5 text-sm ${cardClass}`}
              >
                {DEMO_PERSONAS.map((p) => (
                  <option key={p.id} value={p.id}>{p.label}</option>
                ))}
              </select>
            </div>
            <div aria-live="polite" data-testid="feedback-banner" className="flex items-end">
              <p className={`w-full rounded border border-slate-600 px-3 py-1.5 text-xs font-medium ${mutedClass}`}>
                {feedback}
              </p>
            </div>
          </div>
        </section>

        {activeTab === "queue" ? (
          <div className="grid grid-cols-1 gap-4 lg:grid-cols-[22rem_1fr]">
            <section aria-labelledby="queue-heading" className={`min-w-0 rounded-lg border p-3 ${cardClass}`}>
              <h2 id="queue-heading" className="text-sm font-bold uppercase tracking-wide">
                Fila Priorizada por SLA
              </h2>
              <ul className="mt-3 space-y-2">
                {tenantCases.map((c) => {
                  const active = c.id === selectedCase?.id;
                  return (
                    <li key={c.id}>
                      <button
                        type="button"
                        onClick={() => setSelectedId(c.id)}
                        data-testid={`case-row-${c.id}`}
                        className={`w-full rounded-md border p-3 text-left transition-colors ${
                          active ? "border-sky-400 bg-sky-950/60 text-white" : `${cardClass} hover:border-slate-500`
                        }`}
                      >
                        <div className="flex items-center justify-between gap-2 text-xs">
                          <span className="font-mono font-semibold">{c.externalRef}</span>
                          <span>SLA {c.slaRemainingMinutes}m</span>
                        </div>
                        <p className="mt-1 text-sm font-semibold">{c.title}</p>
                        <div className="mt-2 flex flex-wrap items-center justify-between gap-2">
                          <span className="text-xs font-bold">{formatCurrencyBRL(c.financialImpact, c.currency)}</span>
                          <StatusPill status={c.status} />
                        </div>
                      </button>
                    </li>
                  );
                })}
              </ul>
            </section>

            <div className="min-w-0 space-y-3">
              {selectedCase ? (
                <>
                  <div className={`flex flex-wrap items-center justify-between gap-2 rounded-lg border p-3 ${cardClass}`}>
                    <div className="flex flex-wrap items-center gap-2">
                      <button
                        type="button"
                        onClick={handleApprove}
                        data-testid="approve-button"
                        className="rounded-md bg-emerald-700 px-3.5 py-1.5 text-sm font-semibold text-white hover:bg-emerald-600"
                      >
                        Aprovar Writeback (a)
                      </button>
                      <button
                        type="button"
                        onClick={handleReject}
                        data-testid="reject-button"
                        className="rounded-md bg-rose-700 px-3.5 py-1.5 text-sm font-semibold text-white hover:bg-rose-600"
                      >
                        Rejeitar (r)
                      </button>
                    </div>
                    <button
                      type="button"
                      onClick={() => setShowDiff((prev) => !prev)}
                      className="rounded-md border border-slate-500 px-3 py-1.5 text-xs font-semibold hover:bg-slate-800 hover:text-white"
                    >
                      {showDiff ? "Ocultar Evidência (e)" : "Exibir Evidência (e)"}
                    </button>
                  </div>
                  {showDiff && <EvidenceDiffView item={selectedCase} lightMode={lightMode} />}
                </>
              ) : (
                <p className="text-sm">Nenhum caso pendente para este tenant.</p>
              )}
            </div>
          </div>
        ) : (
          <section aria-labelledby="audit-heading" className={`min-w-0 rounded-lg border p-4 ${cardClass}`}>
            <h2 id="audit-heading" className="text-sm font-bold uppercase tracking-wide">
              Trilha de Auditoria Imutável (SHA-256)
            </h2>
            <ul className="mt-3 space-y-2">
              {tenantAudit.map((evt) => (
                <li key={evt.id} className="min-w-0 rounded border border-slate-700/60 p-3 text-xs">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <span className="font-semibold">{evt.eventType} · {evt.actorSub}</span>
                    <span className={mutedClass}>{evt.createdAt}</span>
                  </div>
                  <p className="mt-1 font-mono [overflow-wrap:anywhere]">prev: {evt.prevHash}</p>
                  <p className="font-mono [overflow-wrap:anywhere]">hash: {evt.eventHash}</p>
                </li>
              ))}
            </ul>
          </section>
        )}
      </main>

      <footer className="border-t border-slate-700/60 px-4 py-3 text-center text-xs">
        <p className={mutedClass}>
          fde-ops-workbench-platform · Open-Core Enterprise FDE · PostgreSQL FORCE RLS + Dual-Control + OTel W3C
        </p>
      </footer>

      <HelpModal open={helpOpen} onClose={() => setHelpOpen(false)} lightMode={lightMode} />
    </div>
  );
}
