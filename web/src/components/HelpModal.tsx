import { useEffect } from "react";

export function HelpModal({
  open,
  onClose,
  lightMode,
}: {
  open: boolean;
  onClose: () => void;
  lightMode: boolean;
}) {
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  const panelClass = lightMode
    ? "bg-white text-slate-900 border-slate-300"
    : "bg-slate-900 text-slate-100 border-slate-600";

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/75 p-4"
      role="presentation"
      onClick={onClose}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="help-modal-title"
        className={`w-full max-w-md rounded-lg border p-5 shadow-xl ${panelClass}`}
        onClick={(e) => e.stopPropagation()}
      >
        <div className="flex items-center justify-between border-b border-slate-700/40 pb-3">
          <h2 id="help-modal-title" className="text-base font-bold">
            Atalhos de Teclado e Regras Operacionais
          </h2>
          <button
            type="button"
            onClick={onClose}
            aria-label="Fechar ajuda"
            autoFocus
            className="rounded border border-slate-500 px-2.5 py-1 text-xs font-semibold hover:bg-slate-700 hover:text-white"
          >
            Esc
          </button>
        </div>
        <ul className="mt-3 space-y-2 text-sm">
          <li>
            <kbd className="rounded border border-slate-500 px-1.5 py-0.5 font-mono text-xs">j</kbd>{" "}
            /{" "}
            <kbd className="rounded border border-slate-500 px-1.5 py-0.5 font-mono text-xs">k</kbd>{" "}
            — Próximo / anterior caso na fila SLA
          </li>
          <li>
            <kbd className="rounded border border-slate-500 px-1.5 py-0.5 font-mono text-xs">a</kbd>{" "}
            — Aprovar caso selecionado (dispara Four-Eyes se &ge; R$ 10.000,00)
          </li>
          <li>
            <kbd className="rounded border border-slate-500 px-1.5 py-0.5 font-mono text-xs">e</kbd>{" "}
            — Alternar foco/visibilidade do painel de evidência
          </li>
          <li>
            <kbd className="rounded border border-slate-500 px-1.5 py-0.5 font-mono text-xs">r</kbd>{" "}
            — Rejeitar caso selecionado
          </li>
          <li>
            <kbd className="rounded border border-slate-500 px-1.5 py-0.5 font-mono text-xs">?</kbd>{" "}
            — Abrir ou fechar este guia
          </li>
        </ul>
      </div>
    </div>
  );
}
