import { useEffect, useId, useRef, useState } from "react";
import { ClientListFilters } from "../virtualpos/ClientListFilters";
import { ChargeListFilters } from "../virtualpos/ChargeListFilters";
import { day } from "../general/unifiedDisplay";
import { ChannelTableScroll } from "../../components/ChannelTableScroll";
import { useDirectCancel } from "../cancellations/directCancel";
import { DirectCancelNote } from "../cancellations/DirectCancelNote";
import { label, labelOr } from "../../i18n/label";
import type { ProviderSection, ProviderSource } from "../../routes";
import type { StagingRecord, TableColumn } from "../shared/types";
import { RECORDS_PAGE_SIZE, isActiveSubscription, isPendingCharge, isRejectedCharge, title } from "../shared/utils";
import { filterFieldForColumn, stagingFilters, providerEditFields, virtualPosFieldForColumn } from "../virtualpos/constants";
import { virtualPosColumns, tokuColumns, paykuColumns } from "../virtualpos/columns";
import { ExportButton } from "../shared/ExportButton";
import { stagingExportTarget } from "../shared/exportMapping";
import type { StagingRecordsState } from "./useStagingRecords";

/**
 * Lista de registros de staging de una sección (VirtualPOS, Toku o Payku): filtros, tabla con columnas
 * por recurso, acciones por fila y «Ver más». El estado vive en `useStagingRecords` (AppCore).
 */
export function StagingRecordsList({
  activeSection,
  list,
  loading,
  error,
  vp2Enabled,
  can,
  notices,
  showChannel,
  openVirtualPosClient,
  openVirtualPosPlan,
  openVirtualPosSubscription,
  openVirtualPosCharge,
  vpReturnTarget,
  onVpReturnRestored,
  openVirtualPosPayment,
  openProviderRecord,
  onNewClient,
  onNewPlan,
  onNewSubscription,
  onEditClient,
  onCancelSubscription,
  onNewCharge,
  onCancelCharge,
  onRetryCharge,
  onEditRecord,
  onDeleteRecord,
}: {
  activeSection: ProviderSection;
  list: StagingRecordsState;
  loading: boolean;
  error: string | null;
  vp2Enabled: boolean;
  can: (permission: string) => boolean;
  notices: { client: string | null; plan: string | null; subscription: string | null; charge: string | null };
  showChannel: (source: ProviderSource) => void;
  openVirtualPosClient: (record: StagingRecord) => void | Promise<void>;
  openVirtualPosPlan: (record: Pick<StagingRecord, "external_id">) => void | Promise<void>;
  openVirtualPosSubscription: (record: Pick<StagingRecord, "external_id">) => void | Promise<void>;
  openVirtualPosCharge: (record: StagingRecord) => void | Promise<void>;
  vpReturnTarget?: { resource: "charge" | "client"; id: string; top: number; left: number } | null;
  onVpReturnRestored?: () => void;
  openVirtualPosPayment: (record: Pick<StagingRecord, "external_id">) => void | Promise<void>;
  openProviderRecord: (source: ProviderSource, resource: string, record: Pick<StagingRecord, "external_id">) => void | Promise<void>;
  onNewClient: () => void;
  onNewPlan: () => void;
  onNewSubscription: () => void;
  onEditClient: (record: StagingRecord) => void;
  onCancelSubscription: (record: StagingRecord) => void;
  onNewCharge: (record: StagingRecord) => void;
  onCancelCharge: (record: StagingRecord) => void;
  onRetryCharge: (record: StagingRecord) => void;
  onEditRecord: (record: StagingRecord, source: string, resourceType: string) => void;
  onDeleteRecord: (record: StagingRecord, source: string, resourceType: string) => void;
}) {
  const { isAdmin } = useDirectCancel();
  const filterRowId = useId();
  const [expandedFilters, setExpandedFilters] = useState<string | null>(null);
  const sectionKey = `${activeSection.source}:${activeSection.resource}`;
  const filtersOpen = expandedFilters === sectionKey;
  const chargePilot = activeSection.source === "virtualpos" && activeSection.resource === "charge";
  const clientPilot = activeSection.source === "virtualpos" && activeSection.resource === "client";
  const listPilot = chargePilot || clientPilot;
  const pending = listPilot ? list.vpListPending : loading;
  const unavailable = listPilot && (pending || Boolean(error));
  const root = useRef<HTMLElement>(null);
  useEffect(() => {
    if (!listPilot || !vpReturnTarget || vpReturnTarget.resource !== activeSection.resource || pending || error) return;
    const button = Array.from(root.current?.querySelectorAll<HTMLButtonElement>("[data-charge-id], [data-client-id]") ?? []).find((el) => (el.dataset.chargeId ?? el.dataset.clientId) === vpReturnTarget.id);
    if (!button) return;
    button.focus({ preventScroll: true });
    const scroll = root.current?.querySelector(".channel-table-scroll");
    if (scroll) { scroll.scrollTop = vpReturnTarget.top; scroll.scrollLeft = vpReturnTarget.left; }
    onVpReturnRestored?.();
  }, [listPilot, activeSection.resource, vpReturnTarget, pending, error, onVpReturnRestored]);
  const {
    records,
    setRecordsOffset,
    statusValues,
    filterField,
    setFilterField,
    filterQuery,
    setFilterQuery,
    vpColumnFilters,
    setVpColumnFilters,
    sortColumn,
    setSortColumn,
    sortDirection,
    setSortDirection,
    vpPlatform,
    setVpPlatform,
  } = list;
  const activeFilterCount = Object.values(vpColumnFilters).filter((value) => value.trim()).length;
  const { client: clientSaveNotice, plan: planSaveNotice, subscription: subscriptionSaveNotice, charge: chargeSaveNotice } = notices;
  const baseColumns: TableColumn[] =
    activeSection?.source === "virtualpos"
      ? virtualPosColumns(activeSection.resource)
      : activeSection?.source === "toku"
        ? tokuColumns(activeSection.resource)
        : activeSection?.source === "payku"
          ? paykuColumns(activeSection.resource)
          : [];
  const chargeOrder = ["Cliente", "RUT cliente", "Fecha de cargo", "Estado", "Monto", "Plataforma", "ID subscripción", "Acciones"];
  const clientOrder = ["Nombre", "RUT", "Email", "Telefono", "Plataforma", "Estado", "Acciones"];
  const columns = chargePilot ? [
    { key: "Cargo", label: "Cargo", value: (record: StagingRecord) => record.external_id },
    ...baseColumns.filter((column) => column.key !== "Acciones" || can("virtualpos.charges.cancel") || can("virtualpos.charges.retry"))
      .sort((a, b) => chargeOrder.indexOf(a.key) - chargeOrder.indexOf(b.key)),
  ] : clientPilot ? [
    ...baseColumns.filter((column) => column.key !== "Acciones" || can("virtualpos.clients.update"))
      .sort((a, b) => clientOrder.indexOf(a.key) - clientOrder.indexOf(b.key)),
  ] : baseColumns;
  function toggleColumnSort(column: TableColumn) {
    if (!activeSection || !filterFieldForColumn(activeSection.source, activeSection.resource, column.key)) return;
    if (sortColumn === column.key) {
      setRecordsOffset(0);
      setSortDirection((direction) => direction === "asc" ? "desc" : "asc");
      return;
    }
    setRecordsOffset(0);
    setSortColumn(column.key);
    setSortDirection("asc");
  }
  const exportTarget = stagingExportTarget({
    source: activeSection.source,
    resource: activeSection.resource,
    vpPlatform,
    filterField,
    filterQuery,
    vpColumnFilters,
  });
  const filterOptions = activeSection
    ? (stagingFilters[activeSection.source]?.[activeSection.resource] ?? [])
    : [];
  const availableStatuses = ["status", "secondary_status"].includes(filterField) ? statusValues : [];
  const isStatusFilter = ["status", "secondary_status"].includes(filterField);
  const filterControls = activeSection?.source === "virtualpos" ? null : filterOptions.length ? (
    <section
      className="record-filters"
      aria-label={`Filtros ${activeSection?.label}`}
    >
      <div className="record-filters-copy">
        <p className="eyebrow">BÚSQUEDA</p>
        <strong>Filtrar registros</strong>
      </div>
      <label>
        Campo
        <select
          value={filterField}
          onChange={(event) => {
            setFilterField(event.target.value);
            setFilterQuery("");
            setRecordsOffset(0);
          }}
        >
          {filterOptions.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </select>
      </label>
      <label className="record-filter-query">
        {isStatusFilter ? (filterField === "secondary_status" ? "Estado secundario" : "Estado") : "Buscar"}
        {isStatusFilter ? (
          <select
            value={filterQuery}
            onChange={(event) => { setFilterQuery(event.target.value); setRecordsOffset(0); }}
          >
            <option value="">Todos los estados</option>
            {availableStatuses.map((status) => (
              <option key={status} value={status}>{label(filterField === "secondary_status" ? "secondaryStatus" : "status", status)}</option>
            ))}
          </select>
        ) : (
          <input
            value={filterQuery}
            onChange={(event) => { setFilterQuery(event.target.value); setRecordsOffset(0); }}
            placeholder={`Buscar por ${filterOptions.find((option) => option.value === filterField)?.label ?? "campo"}`}
          />
        )}
      </label>
      <button
        className="clear-filter-button"
        disabled={!filterQuery && filterField === filterOptions[0]?.value}
        onClick={() => {
          setFilterField(filterOptions[0]?.value ?? "");
          setFilterQuery("");
          setRecordsOffset(0);
        }}
      >
        Restablecer
      </button>
    </section>
  ) : null;
  return (
    <main ref={root} className={`app-shell detail-page provider-page channel-list-page${chargePilot ? " vp-charge-pilot" : clientPilot ? " vp-client-pilot" : ""}`}>
      <header className="channel-list-heading">
        <div><p className="eyebrow">{title(activeSection.source)}</p><h1>{activeSection.label}</h1></div>
        <button type="button" className="back-button" onClick={() => showChannel(activeSection.source)}>
          Volver al resumen {title(activeSection.source)}
        </button>
      </header>
      {activeSection.source === "virtualpos" ? (
        <div className="vp-platform-filter" role="group" aria-label="Cuenta VirtualPOS">
          {(["all", "virtualpos1", "virtualpos2"] as const).filter((p) => p !== "virtualpos2" || vp2Enabled).map((p) => (
            <button
              key={p}
              type="button"
              className={`vp-platform-btn${vpPlatform === p ? " active" : ""}`}
              aria-pressed={vpPlatform === p}
              onClick={() => { setVpPlatform(p); setRecordsOffset(0); }}
            >
              {p === "all" ? "Todas" : p === "virtualpos1" ? "VP 1" : "VP 2"}
            </button>
          ))}
        </div>
      ) : null}
      {filterControls}
      {clientPilot ? <ClientListFilters values={vpColumnFilters} setValues={setVpColumnFilters} onResetOffset={() => setRecordsOffset(0)} open={filtersOpen}
        onToggle={() => setExpandedFilters(filtersOpen ? null : sectionKey)} /> : chargePilot ? <ChargeListFilters values={vpColumnFilters} setValues={setVpColumnFilters} onResetOffset={() => setRecordsOffset(0)} open={filtersOpen}
        onToggle={() => setExpandedFilters(filtersOpen ? null : sectionKey)} /> : activeSection.source === "virtualpos" ? (
        <div className="vp-platform-filter">
          <button type="button" className="channel-filter-toggle" aria-expanded={filtersOpen} aria-controls={filterRowId}
            onClick={() => setExpandedFilters(filtersOpen ? null : sectionKey)}>
            Filtros por columna{activeFilterCount ? ` (${activeFilterCount})` : ""} <span aria-hidden="true">{filtersOpen ? "▴" : "▾"}</span>
          </button>
          <button
            className="clear-filter-button"
            disabled={!Object.values(vpColumnFilters).some((value) => value.trim())}
            onClick={() => { setVpColumnFilters({}); setRecordsOffset(0); }}
          >
            Limpiar filtros
          </button>
        </div>
      ) : null}
      <section className="panel provider-panel">
        <div className="panel-heading">
          <div>
            <h3>{chargePilot ? "Cargos registrados" : clientPilot ? "Clientes registrados" : "Listado de registros"}</h3>
          </div>
          <span aria-live="polite">{pending ? "Cargando" : listPilot ? error ? "Consulta no disponible" : `${records.total.toLocaleString("es-CL")} ${records.total === 1 ? "registro" : "registros"}` : `${records.total} registros`}</span>
          {exportTarget && (!exportTarget.viewPermission || can(exportTarget.viewPermission)) ? (
            unavailable ? <button type="button" className="export-trigger" disabled>Exportar</button> : <ExportButton
              entity={exportTarget.entity}
              canal={exportTarget.canal}
              params={exportTarget.params}
              window={{ offset: 0, limit: Math.max(1, records.items.length) }}
              ignoredFilters={exportTarget.ignored}
              canPii={can("export.pii")}
            />
          ) : null}
        </div>
        {activeSection.source === "virtualpos" && activeSection.resource === "client" && can("virtualpos.clients.update") ? (
          <button className="new-client-button" onClick={onNewClient}>+ Nuevo cliente</button>
        ) : null}
        {activeSection.source === "virtualpos" && activeSection.resource === "plan" ? (
          <button className="new-client-button" onClick={onNewPlan}>+ Nuevo plan</button>
        ) : null}
        {activeSection.source === "virtualpos" && activeSection.resource === "subscription" ? (
          <button className="new-client-button" onClick={onNewSubscription}>+ Nueva suscripción</button>
        ) : null}
        {clientSaveNotice ? <p className="success-message" role="status">{clientSaveNotice}</p> : null}
        {planSaveNotice ? <p className="success-message" role="status">{planSaveNotice}</p> : null}
        {subscriptionSaveNotice ? <p className="success-message" role="status">{subscriptionSaveNotice}</p> : null}
        {chargeSaveNotice ? <p className="success-message" role="status">{chargeSaveNotice}</p> : null}
        {error ? listPilot ? <div className="error-message" role="alert"><p>{error}</p><button type="button" className="secondary-button" disabled={pending} onClick={list.reload}>Reintentar consulta</button></div> : <p className="error-message">{error}</p> : null}
        {listPilot && pending ? <p role="status" className="vp-charge-feedback">{records.items.length ? `Actualizando ${clientPilot ? "clientes" : "cargos"}. Los registros visibles corresponden a la consulta anterior.` : `Cargando ${clientPilot ? "clientes" : "cargos"}…`}</p> : null}
        {!pending && !error && records.items.length === 0 ? (
          listPilot ? <div className="vp-charge-empty" role="status"><strong>{activeFilterCount ? (clientPilot ? "No hay clientes que coincidan con estos filtros." : "No hay cargos que coincidan con estos filtros.") : (clientPilot ? "No hay clientes registrados en esta cuenta o canal." : "No hay cargos registrados en esta cuenta o canal.")}</strong>
            <p>{activeFilterCount ? (clientPilot ? "Cambia los criterios o limpia los filtros para consultar todos los clientes disponibles." : "Cambia los criterios o limpia los filtros para consultar todos los cargos disponibles.") : "Pide a un administrador revisar la última sincronización si esperabas encontrar datos."}</p></div> : <p>Sin registros sincronizados para este recurso.</p>
        ) : null}
        {records.items.length > 0 ? (
          <ChannelTableScroll label={`${activeSection.label} de ${title(activeSection.source)}`}>
            <table aria-busy={listPilot ? pending : undefined}>
                <thead>
                  <tr>
                  {columns.map((column) => {
                    const sortable = Boolean(activeSection && filterFieldForColumn(activeSection.source, activeSection.resource, column.key));
                    const activeSort = sortColumn === column.key;
                    return (
                      <th
                        key={column.key}
                        aria-sort={activeSort ? (sortDirection === "asc" ? "ascending" : "descending") : undefined}
                      >
                        {sortable ? (
                          <button
                            className={`table-sort-button${activeSort ? " active" : ""}`}
                            title={`Ordenar por ${column.label}${activeSort ? " en sentido inverso" : ""}`}
                            onClick={() => toggleColumnSort(column)}
                          >
                            {column.label}
                            <span className="table-sort-indicator" aria-hidden="true">
                              {activeSort ? (sortDirection === "asc" ? "↑" : "↓") : "↕"}
                            </span>
                          </button>
                        ) : column.label}
                      </th>
                    );
                  })}
                  </tr>
                  {activeSection.source === "virtualpos" && !listPilot ? (
                    <tr id={filterRowId} className="table-column-filters" hidden={!filtersOpen}>
                      {columns.map((column) => {
                        const field = virtualPosFieldForColumn(activeSection.resource, column.key);
                        if (!field) return <th key={column.key} />;
                        const update = (key: string, value: string) => {
                          setVpColumnFilters((current) => ({ ...current, [key]: value }));
                          setRecordsOffset(0);
                        };
                        if (field === "amount") {
                          return <th key={column.key} className="range-filter"><input aria-label="Monto mínimo" type="number" value={vpColumnFilters.amount_min ?? ""} onChange={(event) => update("amount_min", event.target.value)} placeholder="Mín." /><input aria-label="Monto máximo" type="number" value={vpColumnFilters.amount_max ?? ""} onChange={(event) => update("amount_max", event.target.value)} placeholder="Máx." /></th>;
                        }
                        if (["suscription_date", "canceled_at", "charge_date", "authorized_at"].includes(field)) {
                          return <th key={column.key} className="range-filter"><input aria-label={`${column.label} desde`} type="date" value={vpColumnFilters.date_from ?? ""} onChange={(event) => update("date_from", event.target.value)} /><input aria-label={`${column.label} hasta`} type="date" value={vpColumnFilters.date_to ?? ""} onChange={(event) => update("date_to", event.target.value)} /></th>;
                        }
                        return <th key={column.key}><input aria-label={`Buscar por ${column.label}`} value={vpColumnFilters[field] ?? ""} onChange={(event) => update(field, event.target.value)} placeholder="Buscar" /></th>;
                      })}
                    </tr>
                  ) : null}
                </thead>
              <tbody>
                {records.items.map((record) => (
                  <tr key={record.id}>
                    {columns.map((column) => (
                      <td key={column.key} className={column.key.startsWith("RUT") ? "mono" : undefined}>
                        {clientPilot && column.key === "Nombre" ? <button className="record-link vp-client-open" data-client-id={record.id} disabled={unavailable}
                          aria-label={`Ver cliente ${column.value(record)}`} onClick={() => void openVirtualPosClient(record)}>{column.value(record)}<span>Ver ficha</span></button> : chargePilot && column.key === "Cargo" ? <button className="record-link vp-charge-open" data-charge-id={record.external_id} disabled={unavailable}
                          aria-label={`Ver cargo ${record.external_id}`} onClick={() => void openVirtualPosCharge(record)}>Ver cargo<span className="mono">{record.external_id}</span></button> : activeSection.source === "virtualpos" &&
                        activeSection.resource === "subscription" &&
                        column.key === "Acciones" ? (
                          isActiveSubscription(record) ? (
                            <div className="table-actions-group">
                              {isAdmin ? (
                                <button
                                  className="cancel-subscription-button cancel-subscription-button-table"
                                  onClick={() => onCancelSubscription(record)}
                                >
                                  Cancelar Sub
                                </button>
                              ) : <DirectCancelNote compact />}
                              <button
                                className="create-charge-button create-charge-button-table"
                                onClick={() => onNewCharge(record)}
                              >
                                + Cargo
                              </button>
                            </div>
                          ) : (
                            "-"
                          )
                        ) : activeSection.source === "virtualpos" &&
                          activeSection.resource === "charge" &&
                          column.key === "ID subscripción" ? (
                          record.subscription_id && can("virtualpos.subscriptions.view") ? (
                            <button
                              className="record-link"
                              disabled={unavailable}
                              aria-label={`Ver ficha de suscripción ${record.subscription_id}`}
                              onClick={() => void openVirtualPosSubscription({ external_id: record.subscription_id! })}
                            >
                              {record.subscription_id}
                            </button>
                          ) : (
                            <span>{column.value(record)}</span>
                          )
                        ) : activeSection.source === "virtualpos" &&
                          activeSection.resource === "payment" &&
                          column.key === "RUT cliente" ? (
                          <button
                            className="record-link"
                            aria-label={`Ver ficha de transacción ${column.value(record)}`}
                            onClick={() => void openVirtualPosPayment(record)}
                          >
                            {column.value(record)}
                          </button>
                        ) : activeSection.source === "virtualpos" &&
                          activeSection.resource === "charge" &&
                          column.key === "Acciones" ? (
                          <div className="table-actions-group">
                            {isPendingCharge(record) && can("virtualpos.charges.cancel") ? (
                              <button
                                className="cancel-charge-button"
                                disabled={unavailable}
                                onClick={() => onCancelCharge(record)}
                              >
                                Cancelar
                              </button>
                            ) : isRejectedCharge(record) && can("virtualpos.charges.retry") ? (
                              <button
                                className="retry-charge-button"
                                disabled={unavailable}
                                onClick={() => onRetryCharge(record)}
                              >
                                Reintentar
                              </button>
                            ) : null}
                          </div>
                        ) : activeSection.source === "virtualpos" &&
                          activeSection.resource === "client" &&
                          column.key === "Acciones" ? (
                          <button
                            className="edit-button edit-button-table"
                            disabled={unavailable}
                            onClick={() => onEditClient(record)}
                          >
                            Editar
                          </button>
                        ) : activeSection.source === "virtualpos" &&
                          activeSection.resource === "client" &&
                          column.key === "RUT" ? (
                          <button
                            className="record-link"
                            disabled={unavailable}
                            aria-label={`Ver ficha de cliente ${column.value(record)}`}
                            onClick={() => void openVirtualPosClient(record)}
                          >
                            {column.value(record)}
                          </button>
                        ) : activeSection.source === "virtualpos" &&
                          activeSection.resource === "plan" &&
                          column.key === "Nombre" ? (
                          <button
                            className="record-link"
                            aria-label={`Ver ficha de plan ${column.value(record)}`}
                            onClick={() => void openVirtualPosPlan(record)}
                          >
                            {column.value(record)}
                          </button>
                        ) : activeSection.source === "virtualpos" &&
                          activeSection.resource === "subscription" &&
                          column.key === "RUT cliente" ? (
                          <button
                            className="record-link"
                            aria-label={`Ver ficha de suscripción ${column.value(record)}`}
                            onClick={() =>
                              void openVirtualPosSubscription(record)
                            }
                          >
                            {column.value(record)}
                          </button>
                        ) : activeSection.source === "toku" &&
                          activeSection.resource === "customer" &&
                          column.key === "RUT" ? (
                          <button
                            className="record-link"
                            disabled={unavailable}
                            aria-label={`Ver ficha de cliente ${column.value(record)}`}
                            onClick={() =>
                              void openProviderRecord("toku", "customer", record)
                            }
                          >
                            {column.value(record)}
                          </button>
                        ) : activeSection.source === "toku" &&
                          column.key === "RUT cliente" ? (
                          <button
                            className="record-link"
                            aria-label={`Ver ficha de ${activeSection.label} ${column.value(record)}`}
                            onClick={() =>
                              void openProviderRecord(
                                "toku",
                                activeSection.resource,
                                record,
                              )
                            }
                          >
                            {column.value(record)}
                          </button>
                        ) : (activeSection.source === "toku" ||
                            activeSection.source === "payku") &&
                          column.key === "ID" ? (
                          <button
                            className="record-link"
                            aria-label={`Ver ficha de ${activeSection.label} ${column.value(record)}`}
                            onClick={() =>
                              void openProviderRecord(
                                activeSection.source,
                                activeSection.resource,
                                record,
                              )
                            }
                          >
                            {column.value(record)}
                          </button>
                        ) : column.key === "Acciones" ? (
                          <div className="table-actions">
                            {(providerEditFields[activeSection.source]?.[activeSection.resource] ?? []).length > 0 ? (
                              <button
                                className="edit-button edit-button-table"
                                onClick={() => onEditRecord(record, activeSection.source, activeSection.resource)}
                              >
                                Editar
                              </button>
                            ) : null}
                            {!isAdmin && activeSection.resource === "subscription" ? <DirectCancelNote compact /> : (
                              <button
                                className="delete-button delete-button-table"
                                onClick={() => onDeleteRecord(record, activeSection.source, activeSection.resource)}
                              >
                                Eliminar
                              </button>
                            )}
                          </div>
                        ) : chargePilot && column.key === "Fecha de cargo" ? day(String(record.payload.charge_date ?? "")) : column.key === "Estado sec." && record.resource_type === "subscription" ? (
                          <span className={`badge badge-${record.secondary_status === "cobrable" ? "green" : record.secondary_status === "incobrable" ? "orange" : record.secondary_status === "inactiva" ? "gray" : "blue"}`}>{labelOr("secondaryStatus", record.secondary_status, "—")}</span>
                        ) : (
                          column.value(record)
                        )}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </ChannelTableScroll>
        ) : null}
        {records.items.length < records.total ? (
          <div className="table-load-more">
            <span>Mostrando {records.items.length.toLocaleString("es-CL")} de {records.total.toLocaleString("es-CL")}</span>
            <button disabled={pending || (listPilot && Boolean(error))} onClick={() => setRecordsOffset((offset) => offset + RECORDS_PAGE_SIZE)}>
              {pending ? "Cargando..." : "Ver más"}
            </button>
          </div>
        ) : null}
      </section>
    </main>
  );
}
