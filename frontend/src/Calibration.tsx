import { useEffect, useState, type FormEvent } from "react";
import { api, number, vesselPath, type Tank } from "./api";

type Calibration = {
  source: string; reference_density: number; trim_m: number; revision: string; rows: number[][];
};
const header = "sounding_m,volume_m3,lcg_m,tcg_m,vcg_m,fsm_tm";
const calibrationPath = (vesselId: string, tankId: string) =>
  `${vesselPath(vesselId)}/tanks/${encodeURIComponent(tankId)}/calibration`;

export function CalibrationEditor({ vesselId, tanks }: { vesselId: string; tanks: Tank[] }) {
  const [tank, setTank] = useState("");
  const [table, setTable] = useState<Calibration | null>();
  const [message, setMessage] = useState("");
  const [saving, setSaving] = useState(false);
  useEffect(() => {
    setTable(undefined); setMessage("");
    if (!tank) return;
    const controller = new AbortController();
    api<{ calibration: Calibration | null }>(calibrationPath(vesselId, tank), { signal: controller.signal })
      .then(data => setTable(data.calibration))
      .catch((error: Error) => { if (!controller.signal.aborted) setMessage(error.message); });
    return () => controller.abort();
  }, [vesselId, tank]);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setSaving(true); setMessage("");
    try {
      const response = await api<{ calibration: Calibration }>(calibrationPath(vesselId, tank), {
        method: "PUT", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          csv_text: form.get("csv"), source: form.get("source"), reference_density: Number(form.get("density")),
          trim_m: Number(form.get("trim")), confirmed_coordinates: form.get("confirmed") === "on",
        }),
      });
      setTable(response.calibration);
      setMessage(`Калибровка сохранена · ${response.calibration.rows.length} строк.`);
    } catch (error) { setMessage((error as Error).message); }
    finally { setSaving(false); }
  }

  return <details className="card card-body"><summary>Калибровки танков</summary>
    {tanks.length === 0 && <p>Добавьте танк в реестр.</p>}
    {!!tanks.length && <label className="reviewer">Танк<select value={tank} disabled={saving} onChange={event => setTank(event.target.value)}>
      <option value="">Выберите танк</option>{tanks.map(item => <option key={item.id} value={item.id}>{item.tank_code}</option>)}
    </select></label>}
    {tank && table !== undefined && <form key={tank + (table?.revision ?? "")} onSubmit={submit}>
      <p>Вставьте таблицу замеров CSV с указанными столбцами. Единицы — м, м³ и т·м. Система координат — AP / правый борт / BL.</p>
      <label>Калибровочная таблица<textarea name="csv" rows={7} required maxLength={250000}
        defaultValue={table ? [header, ...table.rows.map(row => row.join(","))].join("\n") : header + "\n"}/></label>
      <div className="form-grid"><label>Плотность для исходных FSM, т/м³<input type="number" name="density" required min="0.001" max="3" step="any" defaultValue={table?.reference_density}/></label>
        <label>Дифферент таблицы, м<input type="number" name="trim" min="-20" max="20" step="any" required defaultValue={table?.trim_m}/></label></div>
      <label>Документ и страница<input name="source" required minLength={3} maxLength={500} defaultValue={table?.source}/></label>
      <label className="check"><input name="confirmed" type="checkbox" required/>Сверил таблицу, координаты, единицы и дифферент</label>
      <button className="button primary" disabled={saving}>Сохранить калибровку</button>
    </form>}
    {!!message && <p role="status">{message}</p>}
  </details>;
}

export function SoundingFields({ vesselId, tankId, row }: { vesselId: string; tankId: string; row: number }) {
  const [table, setTable] = useState<Calibration | null>();
  const [error, setError] = useState("");
  useEffect(() => {
    if (!tankId) return;
    const controller = new AbortController();
    api<{ calibration: Calibration | null }>(calibrationPath(vesselId, tankId), { signal: controller.signal })
      .then(value => setTable(value.calibration))
      .catch((cause: Error) => { if (!controller.signal.aborted) setError(cause.message); });
    return () => controller.abort();
  }, [vesselId, tankId]);
  if (!tankId) return <p>Выберите танк.</p>;
  if (error) return <p role="alert">{error}</p>;
  if (table === undefined) return <p>Загружаем калибровку…</p>;
  if (!table) return <p>В реестре танков пока нет сверенной таблицы для этого танка.</p>;
  return <>
    <input type="hidden" name={`calibration_${row}`} value={table.revision}/>
    <label>Исправленный замер, м<input required type="number" min={table.rows[0][0]} max={table.rows.at(-1)?.[0]}
      step="any" name={`sounding_${row}`}/></label>
    <label>Фактическая плотность, т/м³<input required type="number" min="0.001" max="3" step="any" name={`density_${row}`}/></label>
    <label>Дифферент при замере, м<input required type="number" min={table.trim_m} max={table.trim_m} step="any" name={`trim_${row}`}/></label>
    <p>Диапазон замеров {number(table.rows[0][0])}–{number(table.rows.at(-1)?.[0] ?? 0)} м. Таблица для дифферента {number(table.trim_m)} м.</p>
  </>;
}
