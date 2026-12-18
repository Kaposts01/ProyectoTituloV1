import type { ReactNode } from "react";
import { NavIcon } from "../../components/sidebarIcons";
import { UnifiedPagination } from "../general/UnifiedControls";
import { StatusChip, labelTone } from "../shared/RecordProfile";

export type RecoveryOption<T extends string> = { id: T; label: string };

/** Selector de vista del recuperador: botones segmentados y, debajo, para qué sirve la vista elegida. */
export function RecoveryViews<T extends string>({ label, options, value, onChange, hint, small = false }: {
  label: string; options: RecoveryOption<T>[]; value: T; onChange: (id: T) => void; hint?: string; small?: boolean;
}) {
  return <div className={`recovery-views${small ? " recovery-views-small" : ""}`}>
    <div className="recovery-segment" role="tablist" aria-label={label}>
      {options.map((option) => (
        <button key={option.id} type="button" role="tab" aria-selected={option.id === value} className={option.id === value ? "active" : ""} onClick={() => onChange(option.id)}>{option.label}</button>
      ))}
    </div>
    {hint ? <p className="recovery-hint">{hint}</p> : null}
  </div>;
}

/** Filtros de una vista: Enter o «Buscar» consultan; «Limpiar filtros» aparece solo si hay alguno puesto. */
export function RecoveryFilters({ children, loading, onSearch, activeCount, onClear }: {
  children: ReactNode; loading: boolean; onSearch: () => void; activeCount: number; onClear: () => void;
}) {
  return <form className="filter-bar recovery-filters" aria-label="Filtros del recuperador" onSubmit={(event) => { event.preventDefault(); if (!loading) onSearch(); }}>
    <div className="filter-fields">{children}</div>
    <div className="recovery-filter-actions">
      <button type="submit" className="primary-button" disabled={loading}>{loading ? "Cargando..." : "Buscar"}</button>
      {activeCount > 0 ? <>
        <span className="filter-count"><span className="mono">{activeCount}</span> {activeCount === 1 ? "filtro puesto" : "filtros puestos"}</span>
        <button type="button" className="filter-clear" onClick={onClear}>Limpiar filtros</button>
      </> : null}
    </div>
  </form>;
}

/** Campo con rótulo. */
export function RecoveryField({ label, children }: { label: string; children: ReactNode }) {
  return <label className="filter-field"><span>{label}</span>{children}</label>;
}

/** Estado inicial o sin resultados. */
export function RecoveryEmpty({ heading, children }: { heading: string; children: ReactNode }) {
  return <div className="recovery-empty"><span className="member-card-icon"><NavIcon name="search" className="" /></span><div><h3>{heading}</h3><p>{children}</p></div></div>;
}

/** Tarjeta de resultados: contador, acciones, tabla y paginación. */
export function RecoveryResults({ label, total, offset, limit, shown, loading, onOffset, actions, note, children }: {
  label: string; total: number; offset: number; limit: number; shown: number; loading: boolean; onOffset: (offset: number) => void;
  actions?: ReactNode; note?: ReactNode; children: ReactNode;
}) {
  return <section className="member-card recovery-results" aria-label={`Resultados: ${label}`} aria-busy={loading}>
    <header className="member-card-head">
      <span className="member-card-icon"><NavIcon name="recovery" className="" /></span><h3>{label}</h3>
      <span className="member-count mono" aria-label={`${total.toLocaleString("es-CL")} registros`}>{total.toLocaleString("es-CL")}</span>
      {actions ? <div className="recovery-result-actions">{actions}</div> : null}
    </header>
    {note ? <p className="recovery-note">{note}</p> : null}
    {children}
    <UnifiedPagination offset={offset} limit={limit} total={total} shown={shown} loading={loading} onOffset={onOffset} />
  </section>;
}

/** Estado ya traducido, con punto y color; «—» si no viene informado. */
export function LabelChip({ label }: { label: string }) {
  return label === "—" ? <>—</> : <StatusChip tone={labelTone(label)}>{label}</StatusChip>;
}
