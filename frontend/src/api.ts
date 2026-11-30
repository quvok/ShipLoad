export const API = import.meta.env.VITE_SHIPLOAD_API ||
  (window.location.hostname === "quvok.github.io" ? "http://127.0.0.1:8000/api/v1" : "/api/v1");

export const vesselTypes = {
  general_cargo: "Сухогруз", container: "Контейнеровоз", bulk_carrier: "Балкер",
  tanker: "Танкер", multipurpose: "Многоцелевое судно", other: "Не указан",
};
export const dimensions: Record<string, [string, string]> = {
  loa_m: ["LOA", "Длина наибольшая"], lbp_m: ["LBP", "Длина между перпендикулярами"],
  moulded_breadth_m: ["B", "Теоретическая ширина"], moulded_depth_m: ["D", "Теоретическая высота борта"],
};
export type CoordinateConvention = {
  origin_description: string; vertical_datum_description: string; source_reference?: string;
  x_axis_direction: string; y_axis_direction: string; z_axis_direction: string;
};
export type Vessel = {
  id: string; name: string; vessel_type: keyof typeof vesselTypes;
  coordinate_convention: CoordinateConvention | null;
} & Record<string, unknown>;
export type Source = {
  id: string; original_filename: string; candidate_count: number;
  extraction_status: string; size_bytes: number;
};
export type Revision = { id: string; revision_number: number; values: Record<string, number> };
export type Candidate = {
  field: string; value: number; unit: string; page: number; matched_text: string;
  candidate_index: number; review_status: "PENDING" | "APPROVE" | "REJECT";
  decision: { reviewer_label: string; approved_value: number | null; revision_number: number | null } | null;
};
export type Report = {
  page_count: number; pages_with_text: number; pages_without_text: number[];
  sections: Record<string, { label: string; note: string; status: string; evidence_count: number;
    evidence: { page: number; excerpt: string }[] }>;
  hydrostatic_tables?: {
    row_count: number;
    issues: { page: number; reason: string }[];
    tables: { page: number; columns: { key: string; label: string }[]; rows: number[][] }[];
  };
  table_analysis?: {
    note: string; tables_found: number; pages_checked: number[];
    next_offset?: number | null;
    pages_skipped_by_limit: number[]; pages_skipped_complex?: number[];
    tables: { page: number; label: string; rows: string[][]; note: string }[];
    page_errors: { page: number | null; error: string }[];
  };
};
export type Tank = {
  id: string; name: string; tank_code: string; tank_type: string;
  nominal_capacity_m3: number | null; arrangement_source_reference: string; capacity_source_reference: string | null;
};
export type Condition = { id: string; name: string; item_count: number; vessel_data_revision: string };
export type ConditionDetail = Condition & { notes: string | null; coordinate_convention: CoordinateConvention | null; items: {
  item_id: string; description: string; kind: string; mass_kg: number; source_reference: string;
  tank_id: string | null; sounding_snapshot?: { fsm_tm: number } | null; position: { x_m: number; y_m: number; z_m: number; position_source: string } | null;
}[] };
export type Summary = {
  mass_kg: number; mass_by_kind_kg: Record<string, number>;
  center_m: { x_m: number; y_m: number; z_m: number } | null;
  missing_positions: string[]; lightship_count: number; coordinate_convention: boolean;
};

export async function api<T>(path: string, options?: RequestInit): Promise<T> {
  let response;
  try { response = await fetch(`${API}${path}`, options); }
  catch (error) {
    if (options?.signal?.aborted) throw error;
    throw new Error("Локальный сервер недоступен. Запустите FastAPI и повторите попытку.");
  }
  const body = await response.json().catch(() => null);
  if (!response.ok || body === null) {
    const detail = body?.detail;
    const validation = Array.isArray(detail) && detail.map(item => item.loc.slice(1).join(" → ")).join(", ");
    throw new Error(typeof detail === "string" ? detail : validation ? `Проверьте поля: ${validation}` : `Сервер вернул ошибку (${response.status}).`);
  }
  return body as T;
}
export function post<T>(path: string, data: object) {
  return api<T>(path, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(data) });
}
export const vesselPath = (id: string) => `/vessels/${encodeURIComponent(id)}`;
export const pdfLink = (id: string, page?: number) => `${API}/documents/${encodeURIComponent(id)}/file${page ? `#page=${page}` : ""}`;
export const number = (value: number, digits = 3) => new Intl.NumberFormat("ru", { maximumFractionDigits: digits }).format(value);
export const fileSize = (bytes: number) => bytes < 1048576 ? `${number(bytes / 1024, 1)} КБ` : `${number(bytes / 1048576, 1)} МБ`;
