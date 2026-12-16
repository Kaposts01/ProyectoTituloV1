import { useDirectCancel } from "../cancellations/directCancel";
import { DirectCancelNote } from "../cancellations/DirectCancelNote";
import type { ProviderSource } from "../../routes";
import type { StagingRecord, VirtualPosSubscriptionDetail } from "../shared/types";
import { label, labelOr } from "../../i18n/label";
import { fieldValue } from "../shared/display";
import { text, nested, objectEntries, fieldLabel, renewalText, cardTypeText, isActiveSubscription, isPendingCharge, isRejectedCharge } from "../shared/utils";
import { virtualPosSubscriptionFields } from "./constants";
import { money } from "../general/unifiedDisplay";
import { VirtualPosDetailTable } from "./VirtualPosDetailTable";
import { RecordFields, RecordHero, RecordSection, StatusChip, statusTone, type ProfileField } from "../shared/RecordProfile";

/** Ficha de una suscripción de VirtualPOS: datos, método de pago, cargos y transacciones. */
export function SubscriptionDetailView({
  detail: subscriptionDetail,
  showResourceList,
  openVirtualPosPlan,
  openVirtualPosCharge,
  openVirtualPosPayment,
  onCancelSubscription,
  onNewCharge,
  onCancelCharge,
  onRetryCharge,
  can,
  chargeSaveNotice,
}: {
  detail: VirtualPosSubscriptionDetail;
  showResourceList: (source: ProviderSource, resource: string) => void;
  openVirtualPosPlan: (record: Pick<StagingRecord, "external_id">) => void | Promise<void>;
  openVirtualPosCharge: (record: Pick<StagingRecord, "external_id">) => void | Promise<void>;
  openVirtualPosPayment: (record: Pick<StagingRecord, "external_id">) => void | Promise<void>;
  onCancelSubscription: (record: StagingRecord) => void;
  onNewCharge: (record: StagingRecord) => void;
  onCancelCharge: (record: StagingRecord) => void;
  onRetryCharge: (record: StagingRecord) => void;
  can: (permission: string) => boolean;
  chargeSaveNotice: string | null;
}) {
  const { isAdmin } = useDirectCancel();
  const { subscription } = subscriptionDetail;
  const { payload } = subscription;
  // Estado, monto y moneda van en la cabecera; aquí queda el resto.
  const fields: ProfileField[] = virtualPosSubscriptionFields
    .filter((field) => !["status", "secondary_status", "amount", "currency"].includes(field))
    .map((field) => ({
      key: field, field, label: fieldLabel(field),
      value: field === "last_paid_date" ? (subscription.last_paid_date ? String(subscription.last_paid_date).slice(0, 10) : "—")
        : field === "id" ? text(payload.id, subscription.external_id)
        : field === "plan_name" && payload.plan_id ? <button className="record-link" onClick={() => void openVirtualPosPlan({ external_id: String(payload.plan_id) })}>{text(payload[field])}</button>
        : field === "renewal" ? renewalText(payload[field])
        : fieldValue(field, payload[field]),
    }));
  const secondary = subscription.secondary_status;
  return (
  <main className="app-shell detail-page record-page">
    <button
      className="back-button"
      onClick={() => showResourceList("virtualpos", "subscription")}
    >
      Volver al listado VirtualPOS
    </button>
    <RecordHero eyebrow="VIRTUALPOS / SUSCRIPCIÓN" heading={text(payload.plan_name, subscription.external_id)} icon="subscriptions" amount={payload.amount} currency={payload.currency}
      status={<>
        <StatusChip tone={statusTone(payload.status)}>{fieldValue("status", payload.status)}</StatusChip>
        {secondary ? <span className="record-hero-secondary">{fieldLabel("secondary_status")}: <StatusChip tone={secondary === "cobrable" ? "ok" : secondary === "incobrable" ? "off" : "none"}>{labelOr("secondaryStatus", secondary, "—")}</StatusChip></span> : null}
      </>}>
    {isActiveSubscription(subscription) ? (
      <>
        {isAdmin ? (
          <button
            className="cancel-subscription-button"
            onClick={() => onCancelSubscription(subscriptionDetail.subscription)}
          >
            Cancelar Sub
          </button>
        ) : <DirectCancelNote />}
        <button
          className="create-charge-button"
          onClick={() => onNewCharge(subscriptionDetail.subscription)}
        >
          + Nuevo cargo
        </button>
      </>
    ) : null}
    </RecordHero>
    {chargeSaveNotice ? <p className="save-notice">{chargeSaveNotice}</p> : null}
    <RecordFields fields={fields} />
    <RecordSection heading="Método de pago" icon="charges">
      {objectEntries(subscriptionDetail.payment_method).length ? (
        <dl className="record-fields">
          {objectEntries(subscriptionDetail.payment_method).filter(([field]) => !["bin", "last4carddigit", "last4"].includes(field.toLowerCase())).map(
            ([field, value]) => (
              <div key={field}>
                <dt>{fieldLabel(field)}</dt>
                <dd>{field === "card_type" ? cardTypeText(value) : text(value)}</dd>
              </div>
            ),
          )}
        </dl>
      ) : (
        <p>Sin método de pago disponible en staging.</p>
      )}
    </RecordSection>
    <RecordSection heading="Cargos" hint="Asociados a la suscripción" count={`${subscriptionDetail.charge_total} total`} icon="report" tone="charges">
      <VirtualPosDetailTable records={subscriptionDetail.charges} empty="Sin cargos asociados a la suscripción." columns={[
        { label: "Fecha de cargo", kind: "date", value: (record) => text(record.payload.charge_date, "") },
        { label: "ID Cargo", value: (record) => text(record.payload.id, record.external_id), render: (record) => <button className="record-link" onClick={() => void openVirtualPosCharge(record)}>{text(record.payload.id, record.external_id)}</button> },
        { label: "Estado", value: (record) => label("status", record.payload.status), render: (record) => <StatusChip tone={statusTone(record.payload.status)}>{label("status", record.payload.status)}</StatusChip> },
        { label: "Monto", kind: "amount", value: (record) => text(record.payload.amount, "0"), render: (record) => <span className="mono">{money(text(record.payload.amount, "0"), null)}</span> },
        { label: "Acción", filterable: false, value: () => "", render: (record) => isPendingCharge(record) && can("virtualpos.charges.cancel") ? <button className="cancel-charge-button" onClick={() => onCancelCharge(record)}>Cancelar</button> : isRejectedCharge(record) && can("virtualpos.charges.retry") ? <button className="retry-charge-button" onClick={() => onRetryCharge(record)}>Reintentar</button> : null },
      ]} />
    </RecordSection>
    <RecordSection heading="Transacciones del cliente" hint="Disponibles por RUT en la misma cuenta" count={`${subscriptionDetail.payment_total} total`} icon="charges" tone="transactions">
      <p className="field-hint">VirtualPOS no entrega un identificador de suscripción en las transacciones, por lo que esta tabla no las asigna individualmente.</p>
      <VirtualPosDetailTable records={subscriptionDetail.payments} empty="Sin transacciones disponibles para este cliente." columns={[
        { label: "Fecha autorización", kind: "date", value: (record) => text(nested(record.payload, "order", "authorized_at"), "") },
        { label: "ID Transacción", value: (record) => record.external_id, render: (record) => <button className="record-link" onClick={() => void openVirtualPosPayment(record)}>{record.external_id}</button> },
        { label: "Estado", value: (record) => label("status", nested(record.payload, "order", "status")), render: (record) => <StatusChip tone={statusTone(nested(record.payload, "order", "status"))}>{label("status", nested(record.payload, "order", "status"))}</StatusChip> },
        { label: "Monto", kind: "amount", value: (record) => text(nested(record.payload, "order", "amount"), "0"), render: (record) => <span className="mono">{money(text(nested(record.payload, "order", "amount"), "0"), null)}</span> },
      ]} />
    </RecordSection>
  </main>
  );
}
