import { useEffect, useState } from "react";
import { api, number, pdfLink, post, vesselPath, type Source, type Tank } from "./api";

type TankCandidate = { page: number; name: string; kind: string; nominal_capacity_m3: number; max_inertia_m4: number };

export function BookletTanks({ vesselId, registered, onAdded }: {
  vesselId: string; registered: Tank[]; onAdded: (tank: Tank) => void;
}) {
  const [documents, setDocuments] = useState<Source[]>([]);
  const [sourceId, setSourceId] = useState("");
  const [rows, setRows] = useState<TankCandidate[]>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const path = vesselPath(vesselId);
  useEffect(() => {
    const controller = new AbortController();
    api<Source[]>(`${path}/documents`, { signal: controller.signal }).then(items => {
      setDocuments(items);
      setSourceId(items[0]?.id ?? "");
    }).catch((cause: Error) => { if (!controller.signal.aborted) setError(cause.message); });
    return () => controller.abort();
  }, [path]);

  async function readTanks() {
    setBusy(true);
    setError("");
    try {
      const result = await api<{ model: { tanks: TankCandidate[] } }>(`/documents/${encodeURIComponent(sourceId)}/booklet-model`);
      setRows(result.model.tanks);
    } catch (cause) { setError((cause as Error).message); }
    finally { setBusy(false); }
  }

  async function addTank(row: TankCandidate) {
    const filename = documents.find(item => item.id === sourceId)?.original_filename;
    if (!filename) return;
    const reference = `${filename}, стр. ${row.page}`;
    setBusy(true);
    setError("");
    try {
      onAdded(await post<Tank>(`${path}/tanks`, {
        tank_code: row.name, name: row.name, tank_type: row.kind, nominal_capacity_m3: row.nominal_capacity_m3,
        arrangement_source_reference: reference, capacity_source_reference: reference,
      }));
    } catch (cause) { setError((cause as Error).message); }
    finally { setBusy(false); }
  }

  if (documents.length === 0 && !error) return null;
  return <details>
    <summary>Кандидаты из судовой книги</summary>
    {error && <p className="error" role="alert">{error}</p>}
    {documents.length > 0 && <>
      <label className="reviewer">Документ<select value={sourceId} disabled={busy} onChange={event => {
        setSourceId(event.target.value);
        setRows(undefined);
        setError("");
      }}>{documents.map(item => <option key={item.id} value={item.id}>{item.original_filename}</option>)}</select></label>
      <button type="button" className="button outline" onClick={() => void readTanks()} disabled={busy || !sourceId}>
        {busy ? "Обработка…" : "Найти танки в PDF"}
      </button>
    </>}
    {rows && <p>Сверьте номинальную вместимость перед добавлением. Центры и моменты при фактическом заполнении берутся по калибровке.</p>}
    {rows?.length === 0 && <p>Распознаваемые ряды танков не найдены.</p>}
    {rows?.map((row, index) => <div key={index} className="history-row">
      <div><strong>{row.name}</strong><p>{number(row.nominal_capacity_m3)} м³ · <a href={pdfLink(sourceId, row.page)} target="_blank" rel="noreferrer">стр. {row.page} ↗</a></p></div>
      <button type="button" className="button outline" disabled={busy || registered.some(tank => tank.tank_code === row.name)}
        onClick={() => void addTank(row)}>{registered.some(tank => tank.tank_code === row.name) ? "В реестре" : "Добавить"}</button>
    </div>)}
  </details>;
}
