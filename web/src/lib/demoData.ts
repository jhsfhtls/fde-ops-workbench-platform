import { AuditEventItem, DemoPersona, OperationalCase } from "@/lib/types";

export const TENANTS = [
  { id: "11111111-1111-4111-8111-111111111111", name: "Tenant Alfa (Varejo BR)" },
  { id: "22222222-2222-4222-8222-222222222222", name: "Tenant Beta (Logistica Sul)" },
] as const;

export const DEMO_PERSONAS: readonly DemoPersona[] = [
  { id: "approver-1", label: "Aprovador 1 (approver)", sub: "usr-approver-1", role: "approver" },
  { id: "approver-2", label: "Aprovador 2 (approver)", sub: "usr-approver-2", role: "approver" },
  { id: "operator-1", label: "Operador (operator)", sub: "usr-operator-1", role: "operator" },
  { id: "viewer-1", label: "Leitor (viewer)", sub: "usr-viewer-1", role: "viewer" },
  { id: "admin-1", label: "Admin (tenant_admin)", sub: "usr-admin-1", role: "tenant_admin" },
];

export const DUAL_CONTROL_THRESHOLD_SCALED = 10000_0000n;

export function parseScaledDecimal(value: string): bigint {
  const [whole, frac = ""] = value.trim().split(".");
  const padded = `${frac}0000`.slice(0, 4);
  return BigInt(`${whole}${padded}`);
}

export function requiresDualControl(financialImpact: string): boolean {
  return parseScaledDecimal(financialImpact) >= DUAL_CONTROL_THRESHOLD_SCALED;
}

export function formatCurrencyBRL(financialImpact: string, currency: string): string {
  const scaled = parseScaledDecimal(financialImpact);
  const numeric = Number(scaled) / 10000;
  return new Intl.NumberFormat("pt-BR", { style: "currency", currency }).format(numeric);
}

export const INITIAL_CASES: OperationalCase[] = [
  {
    id: "case-alfa-01",
    tenantId: TENANTS[0].id,
    externalRef: "NFE-3526-00941",
    caseType: "B5_FISCAL_DIVERGENCE",
    actionType: "APPROVE_FISCAL_CORRECTION",
    title: "Divergência ICMS-ST NF-e 00941 (R$ 15.000,00)",
    financialImpact: "15000.0000",
    currency: "BRL",
    slaRemainingMinutes: 25,
    slaDueAt: "2026-12-13T18:25:00Z",
    status: "proposed",
    version: 1,
    creatorSub: "usr-operator-1",
    firstApproverSub: null,
    secondApproverSub: null,
    idempotencyKey: "11111111:case-alfa-01:APPROVE_FISCAL_CORRECTION",
    originalEvidence: {
      documento: "NF-e 35261200094100",
      cfop_origem: "5102 (Tributação integral)",
      icms_destacado: "R$ 12.400,00",
      divergencia_b5: "Base reduzida Convênio 52/91 não aplicada",
    },
    erpWritebackPayload: {
      erp_endpoint: "POST /api/v1/fiscal/credit-adjustments",
      cfop_destino: "5405",
      valor_ajuste_decimal: "15000.0000",
      moeda: "BRL",
    },
  },
  {
    id: "case-alfa-02",
    tenantId: TENANTS[0].id,
    externalRef: "MDM-CLUST-882",
    caseType: "B8_ENTITY_RESOLUTION",
    actionType: "CONFIRM_ENTITY_GOLDEN_MERGE",
    title: "Fusão Golden Record Cliente Atacado #882",
    financialImpact: "4200.0000",
    currency: "BRL",
    slaRemainingMinutes: 45,
    slaDueAt: "2026-12-13T18:45:00Z",
    status: "proposed",
    version: 1,
    creatorSub: "usr-operator-1",
    firstApproverSub: null,
    secondApproverSub: null,
    idempotencyKey: "11111111:case-alfa-02:CONFIRM_ENTITY_GOLDEN_MERGE",
    originalEvidence: {
      registro_a: "ERP-99102 | Distribuidora Horizonte Ltda",
      registro_b: "CRM-44108 | Horizonte Dist. Matriz",
      score_similaridade: "0.94 (CNPJ raiz + endereço)",
    },
    erpWritebackPayload: {
      erp_endpoint: "POST /api/v1/mdm/golden-merge",
      survivor_id: "ERP-99102",
      merged_id: "CRM-44108",
      valor_carteira: "4200.0000",
    },
  },
  {
    id: "case-beta-01",
    tenantId: TENANTS[1].id,
    externalRef: "SLA-ORD-771",
    caseType: "OPS_SLA_BREACH",
    actionType: "ESCALATE_SLA_BREACH",
    title: "Escalonamento SLA Carga Frigorificada #771",
    financialImpact: "8500.0000",
    currency: "BRL",
    slaRemainingMinutes: 15,
    slaDueAt: "2026-12-13T18:15:00Z",
    status: "proposed",
    version: 1,
    creatorSub: "usr-operator-1",
    firstApproverSub: null,
    secondApproverSub: null,
    idempotencyKey: "22222222:case-beta-01:ESCALATE_SLA_BREACH",
    originalEvidence: {
      ordem: "ORD-771-SUL",
      atraso_estimado: "42 min",
      risco_contratual: "Multa SLA janela fria",
    },
    erpWritebackPayload: {
      erp_endpoint: "POST /api/v1/dispatch/priority-override",
      ordem: "ORD-771-SUL",
      nova_prioridade: "P0_CRITICA",
      valor_risco: "8500.0000",
    },
  },
];

export const INITIAL_AUDIT_EVENTS: AuditEventItem[] = [
  {
    id: "evt-genesis-alfa",
    tenantId: TENANTS[0].id,
    entityId: "case-alfa-01",
    eventType: "action.proposed",
    actorSub: "usr-operator-1",
    prevHash: "0000000000000000000000000000000000000000000000000000000000000000",
    eventHash: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    createdAt: "2026-12-13T17:50:00Z",
  },
];
