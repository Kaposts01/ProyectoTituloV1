import { useEffect, useRef } from "react";
import type { ProviderSource } from "../../routes";
import type { StagingRecord, VirtualPosChargeDetail } from "../shared/types";
import { fieldValue } from "../shared/display";
import { text, fieldLabel, isPendingCharge, isRejectedCharge } from "../shared/utils";
import { vpClientRecordName } from "./columns";
import { RecordFields, RecordHero, RecordSection, StatusChip, statusTone } from "../shared/RecordProfile";

/** Ficha de un cargo de VirtualPOS con sus relaciones. */
export function ChargeDetailView({
  detail: chargeDetail,
  showResourceList,
  openVirtualPosClient,
  openVirtualPosSubscription,
  openVirtualPosPayment,
  onCancelCharge,
  onRetryCharge,
  can,
}: {
  detail: VirtualPosChargeDetail;
  showResourceList: (source: ProviderSource, resource: string) => void;
  openVirtualPosClient: (record: Pick<StagingRecord, "external_id">) => void | Promise<void>;
  openVirtualPosSubscription: (record: Pick<StagingRecord, "external_id">) => void | Promise<void>;
  openVirtualPosPayment: (record: Pick<StagingRecord, "external_id">) => void | Promise<void>;
  onCancelCharge: (record: StagingRecord) => void;
  onRetryCharge: (record: StagingRecord) => void;
  can: (permission: string) => boolean;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  useEffect(() => { heading.current?.focus({ preventScroll: true }); }, [chargeDetail.charge.external_id]);
  const { payload } = chargeDetail.charge;
  return (
  <main className="app-shell detail-page record-page">
    <button className="back-button" onClick={() => showResourceList("virtualpos", "charge")}>
      Volver a cargos VirtualPOS
    </button>
    <RecordHero eyebrow="VIRTUALPOS / CARGO" heading={text(payload.id, chargeDetail.charge.external_id)} headingRef={heading} icon="report" amount={payload.amount} currency={payload.currency}
      status={<StatusChip tone={statusTone(payload.status)}>{fieldValue("status", payload.status)}</StatusChip>}>
      {isPendingCharge(chargeDetail.charge) && can("virtualpos.charges.cancel") ? (
        <button
          className="cancel-charge-button"
          onClick={() => onCancelCharge(chargeDetail.charge)}
        >
          Cancelar en VP
        </button>
      ) : null}
      {isRejectedCharge(chargeDetail.charge) && can("virtualpos.charges.retry") ? (
        <button
          className="retry-charge-button"
          onClick={() => onRetryCharge(chargeDetail.charge)}
        >
          Reintentar en VP
        </button>
      ) : null}
    </RecordHero>
    <RecordFields fields={Object.entries(payload).filter(([field]) => !["status", "amount", "currency"].includes(field)).map(([field, value]) => ({ key: field, field, label: fieldLabel(field), value: fieldValue(field, value) }))} />
    <RecordSection heading="Relaciones" hint="Socio, suscripción y pago de este cargo" icon="members">
      <dl className="record-fields">
        <div><dt>Cliente</dt><dd>{chargeDetail.client ? can("virtualpos.clients.view") ? <button className="record-link" onClick={() => void openVirtualPosClient(chargeDetail.client!)}>{vpClientRecordName(chargeDetail.client)}</button> : vpClientRecordName(chargeDetail.client) : "Sin cliente relacionado"}</dd></div>
        <div><dt>RUT cliente</dt><dd>{chargeDetail.client ? text(chargeDetail.client.payload.social_id) : "—"}</dd></div>
        <div><dt>Suscripción</dt><dd>{chargeDetail.subscription ? can("virtualpos.subscriptions.view") ? <button className="record-link" onClick={() => void openVirtualPosSubscription(chargeDetail.subscription!)}>{chargeDetail.subscription.plan_name ?? chargeDetail.subscription.external_id}</button> : chargeDetail.subscription.plan_name ?? chargeDetail.subscription.external_id : "Sin suscripción relacionada"}</dd></div>
        <div><dt>Transacción</dt><dd>{chargeDetail.payment ? can("virtualpos.payments.view") ? <button className="record-link" onClick={() => void openVirtualPosPayment(chargeDetail.payment!)}>{chargeDetail.payment.external_id}</button> : chargeDetail.payment.external_id : "Sin transacción relacionada"}</dd></div>
      </dl>
    </RecordSection>
  </main>
  );
}
