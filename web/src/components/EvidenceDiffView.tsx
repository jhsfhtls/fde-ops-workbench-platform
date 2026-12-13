import { formatCurrencyBRL, requiresDualControl } from "@/lib/demoData";
import { OperationalCase, WritebackStatus } from "@/lib/types";

const STATUS_META: Record<WritebackStatus, { icon: string; label: string; style: string }> = {
  proposed: {
    icon: "🟡",
    label: "Aguardando Decisão",
    style: "bg-amber-900/80 text-amber-100 border-amber-500",
  },
  pending_second_approval: {
    icon: "🟣",
    label: "Aguardando 2ª Alçada",
    style: "bg-purple-900/80 text-purple-100 border-purple-400",
  },
  queued_outbox: {
    icon: "🔵",
    label: "Na Fila Outbox (Redis)",
    style: "bg-sky-900/80 text-sky-100 border-sky-400",
  },
  dispatched_erp: {
    icon: "✓",
    label: "Confirmado ERP",
    style: "bg-emerald-800 text-white border-emerald-400",
  },
  rejected: {
    icon: "✕",
    label: "Rejeitado",
    style: "bg-rose-800 text-white border-rose-400",
  },
};

export function StatusPill({ status }: { status: WritebackStatus }) {
  const meta = STATUS_META[status];
  return (
    <span
      data-testid="case-status-pill"
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-semibold ${meta.style}`}
    >
      <span aria-hidden="true">{meta.icon}</span>
      <span>{meta.label}</span>
    </span>
  );
}

export function EvidenceDiffView({
  item,
  lightMode,
}: {
  item: OperationalCase;
  lightMode: boolean;
}) {
  const dualControl = requiresDualControl(item.financialImpact);
  const cardBg = lightMode ? "bg-white border-slate-300" : "bg-slate-900 border-slate-700";
  const subBg = lightMode ? "bg-slate-100 border-slate-300" : "bg-slate-950 border-slate-700";
  const mutedText = lightMode ? "text-slate-700" : "text-slate-300";

  return (
    <section aria-labelledby="diff-heading" className={`min-w-0 rounded-lg border p-4 ${cardBg}`}>
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-slate-700/40 pb-3">
        <div className="min-w-0">
          <h2 id="diff-heading" className="text-base font-semibold">
            {item.title}
          </h2>
          <p className={`text-xs ${mutedText}`}>
            Ref: {item.externalRef} · Ação: {item.actionType} · v{item.version}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {dualControl && (
            <span className="rounded border border-amber-500 bg-amber-900/80 px-2 py-0.5 text-xs font-semibold text-amber-100">
              Four-Eyes (&ge; R$ 10.000,00)
            </span>
          )}
          <StatusPill status={item.status} />
        </div>
      </div>

      <dl className="mt-3 grid grid-cols-1 gap-3 text-xs sm:grid-cols-3">
        <div className={`rounded border p-2.5 ${subBg}`}>
          <dt className={mutedText}>Impacto Financeiro</dt>
          <dd className="mt-0.5 text-sm font-bold">
            {formatCurrencyBRL(item.financialImpact, item.currency)}
          </dd>
        </div>
        <div className={`min-w-0 rounded border p-2.5 ${subBg}`}>
          <dt className={mutedText}>Idempotency-Key</dt>
          <dd className="mt-0.5 font-mono text-xs [overflow-wrap:anywhere]">
            {item.idempotencyKey}
          </dd>
        </div>
        <div className={`rounded border p-2.5 ${subBg}`}>
          <dt className={mutedText}>Alçadas Registradas</dt>
          <dd className="mt-0.5 font-mono text-xs">
            1ª: {item.firstApproverSub ?? "—"} | 2ª: {item.secondApproverSub ?? "—"}
          </dd>
        </div>
      </dl>

      <div className="mt-4 grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className={`min-w-0 rounded border p-3 ${subBg}`}>
          <h3 className="text-sm font-semibold">Evidência Original</h3>
          <dl className="mt-2 space-y-1.5 text-xs">
            {Object.entries(item.originalEvidence).map(([k, v]) => (
              <div key={k} className="min-w-0">
                <dt className={`font-medium ${mutedText}`}>{k}</dt>
                <dd className="font-mono [overflow-wrap:anywhere]">{v}</dd>
              </div>
            ))}
          </dl>
        </div>

        <div className={`min-w-0 rounded border p-3 ${subBg}`}>
          <h3 className="text-sm font-semibold">Payload de Writeback ERP</h3>
          <dl className="mt-2 space-y-1.5 text-xs">
            {Object.entries(item.erpWritebackPayload).map(([k, v]) => (
              <div key={k} className="min-w-0">
                <dt className={`font-medium ${mutedText}`}>{k}</dt>
                <dd className="font-mono [overflow-wrap:anywhere]">{v}</dd>
              </div>
            ))}
          </dl>
        </div>
      </div>
    </section>
  );
}
