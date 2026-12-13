export type Role = "viewer" | "operator" | "approver" | "tenant_admin";

export type WritebackStatus =
  | "proposed"
  | "pending_second_approval"
  | "queued_outbox"
  | "dispatched_erp"
  | "rejected";

export interface DemoPersona {
  id: string;
  label: string;
  sub: string;
  role: Role;
}

export interface OperationalCase {
  id: string;
  tenantId: string;
  externalRef: string;
  caseType: string;
  actionType: "APPROVE_FISCAL_CORRECTION" | "CONFIRM_ENTITY_GOLDEN_MERGE" | "ESCALATE_SLA_BREACH";
  title: string;
  financialImpact: string;
  currency: string;
  slaRemainingMinutes: number;
  slaDueAt: string;
  status: WritebackStatus;
  version: number;
  creatorSub: string;
  firstApproverSub: string | null;
  secondApproverSub: string | null;
  idempotencyKey: string;
  originalEvidence: Record<string, string>;
  erpWritebackPayload: Record<string, string>;
  rejectionReason?: string;
}

export interface AuditEventItem {
  id: string;
  tenantId: string;
  entityId: string;
  eventType: string;
  actorSub: string;
  prevHash: string;
  eventHash: string;
  createdAt: string;
}
