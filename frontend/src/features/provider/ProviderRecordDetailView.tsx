import { useDirectCancel } from "../cancellations/directCancel";
import { DirectCancelNote } from "../cancellations/DirectCancelNote";
import type { ProviderSource } from "../../routes";
import type { StagingRecord, ProviderRecordDetail } from "../shared/types";
import { fieldValue } from "../shared/display";
import { text, objectEntries, fieldLabel, providerRecordHeading, title, resourceTitle } from "../shared/utils";
import { recurringFieldLabels, providerEditFields, deletableResources } from "../virtualpos/constants";
import { tokuRelatedColumns } from "../virtualpos/columns";
import { RecordFields, RecordHero, StatusChip, statusTone, type ProfileField } from "../shared/RecordProfile";
import { TokuPaymentMethodProfile } from "../toku/TokuPaymentMethodProfile";

/** Suscripciones y cobros: se muestran con cabecera y tarjetas, igual que en VirtualPOS. */
const CARD_ICONS: Record<string, "subscriptions" | "report" | "charges"> = { subscription: "subscriptions", invoice: "report", transaction: "charges" };

/** Campos de un registro; los objetos (p. ej. «recurring») se abren en un campo por dato. */
function profileFields(payload: Record<string, unknown>): ProfileField[] {
  return Object.entries(payload).flatMap(([field, value]) => {
    const entries = objectEntries(value);
    if (!entries.length) return [{ key: field, field, label: fieldLabel(field), value: fieldValue(field, value) }];
    return entries.map(([subField, subValue]) => ({
      key: `${field}-${subField}`, field: subField, value: fieldValue(subField, subValue),
      label: field === "recurring" ? `Recurrencia ${recurringFieldLabels[subField] ?? fieldLabel(subField)}` : `${fieldLabel(field)} — ${fieldLabel(subField)}`,
    }));
  });
}

/** Ficha genérica de un registro de Toku o Payku con sus registros relacionados. */
export function ProviderRecordDetailView({
  detail: providerRecordDetail,
  showResourceList,
  openProviderRecord,
  onEditRecord,
  onManageTokuSubscription,
  onDeleteRecord,
}: {
  detail: ProviderRecordDetail;
  showResourceList: (source: ProviderSource, resource: string) => void;
  openProviderRecord: (source: ProviderSource, resource: string, record: Pick<StagingRecord, "external_id">) => void | Promise<void>;
  onEditRecord: (record: StagingRecord, source: string, resourceType: string) => void;
  onManageTokuSubscription: (record: StagingRecord) => void;
  onDeleteRecord: (record: StagingRecord, source: string, resourceType: string) => void;
}) {
  const { isAdmin } = useDirectCancel();
  const { record } = providerRecordDetail;
  const { payload } = record;
  const icon = CARD_ICONS[record.resource_type];
  const eyebrow = `${title(record.source).toUpperCase()} / ${resourceTitle(record.resource_type).toUpperCase()}`;
  const fields = profileFields(payload);
  const hasStatus = payload.status !== undefined && payload.status !== null && payload.status !== "";
  const hasAmount = payload.amount !== undefined && payload.amount !== null && payload.amount !== "";
  const actions = <>
      {(providerEditFields[providerRecordDetail.record.source]?.[providerRecordDetail.record.resource_type] ?? []).length > 0 ? (
        <button
          className="edit-button"
          onClick={() => onEditRecord(providerRecordDetail.record, providerRecordDetail.record.source, providerRecordDetail.record.resource_type)}
        >
          Editar
        </button>
      ) : null}
      {providerRecordDetail.record.source === "toku" && providerRecordDetail.record.resource_type === "subscription" ? (
        <button
          className="edit-button"
          onClick={() => onManageTokuSubscription(providerRecordDetail.record)}
        >
          Gestionar estado
        </button>
      ) : null}
      {!isAdmin && providerRecordDetail.record.resource_type === "subscription" ? <DirectCancelNote /> : null}
      {(deletableResources[providerRecordDetail.record.source] ?? []).includes(providerRecordDetail.record.resource_type)
        && (isAdmin || providerRecordDetail.record.resource_type !== "subscription") ? (
        <button
          className="delete-button"
          onClick={() => onDeleteRecord(providerRecordDetail.record, providerRecordDetail.record.source, providerRecordDetail.record.resource_type)}
        >
          Eliminar
        </button>
      ) : null}
  </>;
  return (
  <main className={`app-shell detail-page${icon ? " record-page" : ""}`}>
    <button
      className="back-button"
      onClick={() => showResourceList(providerRecordDetail.record.source as ProviderSource, providerRecordDetail.record.resource_type)}
    >
      Volver al listado {title(providerRecordDetail.record.source)}
    </button>
    {icon ? <RecordHero eyebrow={eyebrow} heading={providerRecordHeading(record)} icon={icon} amount={payload.amount} currency={payload.currency}
      status={hasStatus ? <StatusChip tone={statusTone(payload.status)}>{fieldValue("status", payload.status)}</StatusChip> : null}>{actions}</RecordHero> : <>
      <p className="eyebrow">{eyebrow}</p>
      <h1>{providerRecordHeading(record)}</h1>
      <div className="client-detail-actions">{actions}</div>
    </>}
    {providerRecordDetail.record.source === "toku" && providerRecordDetail.record.resource_type === "payment_method" ? (
      <TokuPaymentMethodProfile payload={providerRecordDetail.record.payload} />
    ) : icon ? (
      <RecordFields fields={fields.filter((item) => !(["amount", "currency"].includes(item.key) && hasAmount) && !(item.key === "status" && hasStatus))} />
    ) : (
      <section className="panel">
        <p className="eyebrow">FICHA COMPLETA</p>
        <dl className="field-list">
          {fields.map((item) => <div key={item.key}><dt>{item.label}</dt><dd>{item.value}</dd></div>)}
        </dl>
      </section>
    )}
    {providerRecordDetail.related.map((group) => (
      <section
        className="panel client-subscriptions"
        key={group.resource_type}
      >
        <div className="panel-heading">
          <div>
            <p className="eyebrow">{group.label.toUpperCase()}</p>
            <h3>Registros relacionados</h3>
          </div>
          <span>{group.items.length} total</span>
        </div>
        {group.items.length ? (
          <div className="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>ID</th>
                  {tokuRelatedColumns(group.resource_type).map((column) => (
                    <th key={column.key}>{column.label}</th>
                  ))}
                  <th>Acción</th>
                </tr>
              </thead>
              <tbody>
                {group.items.map((item) => (
                  <tr key={item.id}>
                    <td>
                      <button
                        className="record-link"
                        onClick={() =>
                          void openProviderRecord(
                            item.source as ProviderSource,
                            group.resource_type,
                            item,
                          )
                        }
                      >
                        {text(item.payload.id, item.external_id)}
                      </button>
                    </td>
                    {tokuRelatedColumns(group.resource_type).map((column) => (
                      <td key={column.key}>{column.value(item)}</td>
                    ))}
                    <td className="action-cell">
                      {item.source === "toku" && group.resource_type === "subscription" ? (
                        <button
                          className="edit-button"
                          onClick={() => onManageTokuSubscription(item)}
                        >
                          Gestionar estado
                        </button>
                      ) : null}
                      {(providerEditFields[item.source]?.[group.resource_type] ?? []).length > 0 && !(item.source === "toku" && group.resource_type === "subscription") ? (
                        <button
                          className="edit-button"
                          onClick={() => onEditRecord(item, item.source, group.resource_type)}
                        >
                          Editar
                        </button>
                      ) : null}
                      {!isAdmin && group.resource_type === "subscription" ? <DirectCancelNote compact /> : null}
                      {(deletableResources[item.source] ?? []).includes(group.resource_type) && !(item.source === "toku" && group.resource_type === "subscription")
                        && (isAdmin || group.resource_type !== "subscription") ? (
                        <button
                          className="delete-button"
                          onClick={() => onDeleteRecord(item, item.source, group.resource_type)}
                        >
                          Eliminar
                        </button>
                      ) : null}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p>Sin registros relacionados.</p>
        )}
      </section>
    ))}
  </main>
  );
}
