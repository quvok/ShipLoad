import { CalibrationEditor, SoundingFields } from "./Calibration";
import { BookletTanks } from "./BookletTanks";
import { StabilityPanel } from "./StabilityPanel";
import { useEffect, useState, type FormEvent } from "react";
import { api, number, post, vesselPath, type Condition, type ConditionDetail, type Revision, type Summary, type Tank, type Vessel } from "./api";

const liquidKinds: Record<string, string> = {
  ballast: "Балласт", fuel_oil: "Топливо", diesel_oil: "Дизельное топливо",
  fresh_water: "Пресная вода", lubricating_oil: "Смазочное масло",
};
const tankKinds: Record<string, string> = { ...liquidKinds, sewage: "Сточные воды", sludge: "Шлам", other: "Прочее" };
const loadKinds: Record<string, string> = {
  lightship: "Судно порожнем", cargo: "Груз", ...liquidKinds, stores: "Судовые запасы", crew_and_effects: "Экипаж и багаж", other: "Прочее",
};
const directions = {
  x: { positive_forward: "В нос", positive_aft: "В корму" },
  y: { positive_starboard: "На правый борт", positive_port: "На левый борт" },
  z: { positive_up: "Вверх", positive_down: "Вниз" },
} as const;

function choices(items: Record<string, string>) {
  return Object.entries(items).map(([key, label]) => <option key={key} value={key}>{label}</option>);
}
const value = (data: FormData, key: string) => String(data.get(key) ?? "").trim();

export function Tanks({ vessel }: { vessel: Vessel }) {
  const [tanks, setTanks] = useState<Tank[]>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [capacity, setCapacity] = useState("");
  const path = `${vesselPath(vessel.id)}/tanks`;
  useEffect(() => {
    const controller = new AbortController();
    api<Tank[]>(path, { signal: controller.signal }).then(setTanks).catch((cause: Error) => {
      if (!controller.signal.aborted) setError(cause.message);
    });
    return () => controller.abort();
  }, [path]);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    setBusy(true); setError("");
    try {
      const tank = await post<Tank>(path, {
        tank_code: value(data, "code"), name: value(data, "name"), tank_type: value(data, "type"),
        arrangement_source_reference: value(data, "reference"), nominal_capacity_m3: capacity ? Number(capacity) : null,
        capacity_source_reference: value(data, "capacity_ref") || null,
      });
      setTanks(current => [...(current ?? []), tank]); form.reset(); setCapacity("");
    } catch (cause) { setError((cause as Error).message); }
    finally { setBusy(false); }
  }
  return <div className="split-grid">
    <section className="card card-body">
      <h2>Реестр танков</h2>
      <CalibrationEditor vesselId={vessel.id} tanks={tanks ?? []}/>
      <BookletTanks vesselId={vessel.id} registered={tanks ?? []} onAdded={tank => setTanks(current => [...(current ?? []), tank])}/>
      {tanks?.length === 0 && <p className="muted">Добавьте танк, чтобы выбрать его при заполнении балласта, топлива или запасов воды.</p>}
      {!tanks && !error && <p className="muted" role="status">Загружаем данные…</p>}
      {tanks?.map(tank => <article className="history-row" key={tank.id}><div><strong>{tank.tank_code} · {tank.name}</strong>
        <p>{tankKinds[tank.tank_type]} · {tank.arrangement_source_reference}</p></div>
        {tank.nominal_capacity_m3 !== null && <span title={tank.capacity_source_reference ?? undefined}>{number(tank.nominal_capacity_m3)} м³</span>}</article>)}
    </section>
    <section className="card card-body"><h2>Добавить танк</h2>
      <form onSubmit={submit}><fieldset disabled={busy} className="form-grid">
        <label>Код танка<input name="code" required maxLength={80}/></label><label>Название<input name="name" required maxLength={120}/></label>
        <label>Тип<select name="type">{choices(tankKinds)}</select></label>
        <label>Вместимость, м³<input type="number" min="0.000001" max={10000000} step="any" value={capacity} onChange={event => setCapacity(event.target.value)}/></label>
        <label className="wide">Источник данных о танке<input required minLength={3} maxLength={500} name="reference" placeholder="Документ и страница"/></label>
        {capacity && <label className="wide">Источник вместимости<input required minLength={3} maxLength={500} name="capacity_ref"/></label>}
      </fieldset>{error && <p className="error" role="alert">{error}</p>}
      <button className="button primary" disabled={busy}>{busy ? "Сохраняем…" : "Добавить танк"}</button></form>
    </section>
  </div>;
}

export function Loading({ vessel, openTanks }: { vessel: Vessel; openTanks: () => void }) {
  const [conditions, setConditions] = useState<Condition[]>();
  const [tanks, setTanks] = useState<Tank[]>([]);
  const [revisions, setRevisions] = useState<Revision[]>([]);
  const [selected, setSelected] = useState("");
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState("");
  const path = vesselPath(vessel.id);
  useEffect(() => {
    const controller = new AbortController();
    const options = { signal: controller.signal };
    const showError = (cause: Error) => { if (!controller.signal.aborted) setError(cause.message); };
    api<Condition[]>(`${path}/loading-conditions`, options).then(data => {
      setConditions(data);
      setSelected(current => current || data[0]?.id || "");
    }).catch(showError);
    api<Tank[]>(`${path}/tanks`, options).then(setTanks).catch(showError);
    api<Revision[]>(`${path}/data-revisions`, options).then(setRevisions).catch(showError);
    return () => controller.abort();
  }, [path]);
  return <>
    <div className="section-title loading-title"><h2>Загрузочные условия</h2>
      <button className="button primary" onClick={() => setEditing(current => !current)}>{editing ? "Закрыть форму" : "＋ Новое условие"}</button></div>
    {error && <p className="error" role="alert">{error}</p>}
    {editing && <ConditionForm vessel={vessel} tanks={tanks} revisions={revisions} openTanks={openTanks} onSaved={condition => {
      setConditions(current => [condition, ...(current ?? [])]); setSelected(condition.id); setEditing(false);
    }}/>}
    <div className="workspace-grid">
      <section className="card card-body"><h3>Сохранённые условия</h3>
        {conditions?.length === 0 && <p className="muted">Условия появятся здесь после сохранения.</p>}
        {conditions?.map(item => <button key={item.id} className="file-row" aria-current={selected === item.id ? "true" : undefined}
          onClick={() => setSelected(item.id)}><span><strong>{item.name}</strong><small>Позиций: {item.item_count}</small></span></button>)}</section>
      {selected ? <WeightResult key={selected} id={selected} vesselId={vessel.id}/> : <section className="card card-body empty"><h3>Сводка масс</h3>
        <p>Добавьте позиции загрузки, чтобы получить построчную ведомость и суммы по категориям.</p></section>}
    </div>
  </>;
}

function ConditionForm({ vessel, tanks, revisions, openTanks, onSaved }: {
  vessel: Vessel; tanks: Tank[]; revisions: Revision[]; openTanks: () => void; onSaved: (condition: Condition) => void;
}) {
  const [rows, setRows] = useState([{ id: 1, kind: "lightship" }]);
  const [next, setNext] = useState(2);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [includeConvention, setIncludeConvention] = useState(false);
  const [soundingRows, setSoundingRows] = useState<Record<number, boolean>>({});
  const [tankByRow, setTankByRow] = useState<Record<number, string>>({});
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (saving) return;
    const data = new FormData(event.currentTarget);
    if (rows.some(({ id, kind }) => liquidKinds[kind] && soundingRows[id] && !data.get(`calibration_${id}`))) {
      setError("Для введённого замера дождитесь калибровки или выберите ручную массу.");
      return;
    }
    const items = rows.map(({ id, kind }) => ({
      item_id: String(id), kind, description: value(data, `name_${id}`),
      mass_kg: data.get(`calibration_${id}`) ? null : Number(value(data, `mass_${id}`)) * 1000,
      sounding: data.get(`calibration_${id}`) ? {
        revision: value(data, `calibration_${id}`), sounding_m: Number(value(data, `sounding_${id}`)),
        density: Number(value(data, `density_${id}`)), trim_m: Number(value(data, `trim_${id}`)),
      } : null,
      source_reference: value(data, `source_${id}`),
      tank_id: liquidKinds[kind] ? value(data, `tank_${id}`) : null,
      position: !value(data, `position_${id}`) ? null : {
        x_m: Number(value(data, `x_${id}`)), y_m: Number(value(data, `y_${id}`)), z_m: Number(value(data, `z_${id}`)),
        position_source: value(data, `position_${id}`),
      },
    }));
    setSaving(true); setError("");
    try {
      onSaved(await post<Condition>("/loading-conditions", {
        vessel_id: vessel.id, name: value(data, "name"), vessel_data_revision: value(data, "revision"), items,
        notes: value(data, "notes") || null,
        coordinate_convention: includeConvention ? {
          origin_description: value(data, "origin"), vertical_datum_description: value(data, "datum"),
          source_reference: value(data, "axes_source"), x_axis_direction: value(data, "axis_x"),
          y_axis_direction: value(data, "axis_y"), z_axis_direction: value(data, "axis_z"),
        } : null,
      }));
    } catch (cause) { setError((cause as Error).message); }
    finally { setSaving(false); }
  }

  return <form className="card card-body condition-form" onSubmit={submit}><h3>Новое загрузочное условие</h3>
    <fieldset className="form-grid" disabled={saving}>
      <label>Название условия<input name="name" required maxLength={120} placeholder="Перед выходом из порта"/></label>
      <label>Ревизия данных<select key={revisions.at(-1)?.id ?? "draft"} name="revision" defaultValue={revisions.at(-1)?.id ?? "draft"}>
        <option value="draft">Черновые данные</option>{revisions.map(item => <option key={item.id} value={item.id}>Ревизия {item.revision_number}</option>)}</select></label>
    </fieldset>
    <fieldset disabled={saving} className="load-row"><legend>Система координат</legend>
      <label className="check"><input type="checkbox" checked={includeConvention} onChange={event => setIncludeConvention(event.target.checked)}/>
        Указать систему координат по документации</label>
      {includeConvention ? <div className="form-grid">
        <label>Начало отсчёта<input name="origin" required minLength={5} maxLength={500}/></label>
        <label>Вертикальная плоскость отсчёта<input name="datum" required minLength={3} maxLength={500}/></label>
        <div className="coordinate-fields wide">{Object.entries(directions).map(([axis, entries]) => <label key={axis}>Положительное направление {axis.toUpperCase()}
          <select name={`axis_${axis}`} defaultValue="" required><option value="">Выберите</option>{choices(entries)}</select></label>)}</div>
        <label className="wide">Источник системы координат<input name="axes_source" required minLength={3} maxLength={500}/></label>
      </div> : <p className="muted">{vessel.coordinate_convention ? "Будет использована система координат из профиля судна." :
        "Без документированной системы координат доступна сумма масс. Координаты всех позиций должны относиться к одной системе."}</p>}
    </fieldset>
    {rows.map(({ id, kind }, index) => <fieldset key={id} disabled={saving} className="load-row">
      <legend>Позиция {index + 1}</legend>
      <div className="form-grid">
        <label>Категория<select value={kind} onChange={event => {
          const nextKind = event.target.value;
          setRows(current => current.map(item => item.id === id ? { id, kind: nextKind } : item));
          setTankByRow(current => ({ ...current, [id]: "" }));
          setSoundingRows(current => ({ ...current, [id]: false }));
        }}>{choices(loadKinds)}</select></label>
        <label>Описание<input name={`name_${id}`} required maxLength={240} placeholder={loadKinds[kind]}/></label>
        {!soundingRows[id] && <label>Масса, т<input name={`mass_${id}`} type="number" min="0.000001" max="1000000" step="any" required/></label>}
        <label>Источник массы или замера<input name={`source_${id}`} required minLength={3} maxLength={500} placeholder="Документ и страница"/></label>
        {liquidKinds[kind] ? <label className="wide">Танк<select name={`tank_${id}`} required value={tankByRow[id] ?? ""} onChange={event => {
          const chosen = event.target.value;
          setTankByRow(current => ({ ...current, [id]: chosen }));
        }}>
          <option value="">Выберите танк</option>{tanks.filter(tank => tank.tank_type === kind).map(tank =>
            <option key={tank.id} value={tank.id}>{tank.tank_code} · {tank.name}</option>)}</select>
          {!tanks.some(tank => tank.tank_type === kind) && <button type="button" className="link" onClick={openTanks}>Открыть реестр танков</button>}</label> : null}
        {liquidKinds[kind] && <label className="check"><input type="checkbox" checked={Boolean(soundingRows[id])} onChange={event => {
          const checked = event.target.checked;
          setSoundingRows(current => ({ ...current, [id]: checked }));
        }}/>Ввести замер по калибровочной таблице</label>}
        {soundingRows[id] ? <SoundingFields key={tankByRow[id]} vesselId={vessel.id} tankId={tankByRow[id] ?? ""} row={id}/>
          : <PositionFields key={kind} id={id} optional={Boolean(liquidKinds[kind])}/>} 
      </div>
      {rows.length > 1 && <button type="button" className="button quiet" onClick={() => setRows(current => current.filter(item => item.id !== id))}>Удалить позицию</button>}
    </fieldset>)}
    <label>Примечание<textarea name="notes" rows={2} maxLength={2000}/></label>
    {error && <p className="error" role="alert">{error}</p>}
    <div className="row-buttons"><button type="button" className="button outline" disabled={saving || rows.length >= 2000}
      onClick={() => { setRows(current => [...current, { id: next, kind: "cargo" }]); setNext(current => current + 1); }}>＋ Добавить позицию</button>
      <button className="button primary" disabled={saving}>{saving ? "Сохраняем…" : "Сохранить и открыть сводку"}</button></div>
  </form>;
}

function PositionFields({ id, optional }: { id: number; optional: boolean }) {
  const [show, setShow] = useState(!optional);
  return <>
    {optional && <label className="wide check"><input type="checkbox" checked={show} onChange={event => setShow(event.target.checked)}/>
      Указать координаты центра жидкости для этого заполнения</label>}
    {show && <>
      <div className="coordinate-fields wide">{["x", "y", "z"].map(axis => <label key={axis}>{axis.toUpperCase()}, м
        <input name={`${axis}_${id}`} type="number" min="-10000" max="10000" step="any" required/></label>)}</div>
      <label className="wide">Источник координат<input name={`position_${id}`} required minLength={3} maxLength={500}/></label>
    </>}
  </>;
}

function WeightResult({ id, vesselId }: { id: string; vesselId: string }) {
  const [condition, setCondition] = useState<ConditionDetail>();
  const [summary, setSummary] = useState<Summary>();
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    const options = { signal: controller.signal };
    const path = `/loading-conditions/${encodeURIComponent(id)}`;
    Promise.all([api<ConditionDetail>(path, options), api<Summary>(`${path}/weight-summary`, options)]).then(([detail, weights]) => {
      setCondition(detail); setSummary(weights);
    }).catch((cause: Error) => { if (!controller.signal.aborted) setError(cause.message); });
    return () => controller.abort();
  }, [id]);
  return <section className="card card-body"><h2>{condition?.name ?? "Сводка масс"}</h2>
    {error && <p className="error" role="alert">{error}</p>}
    {!condition && !error && <p className="muted" role="status">Считаем введённые массы…</p>}
    {condition && summary && <>
      {condition.notes && <p className="muted">{condition.notes}</p>}
      <div className="weight-total"><span>Сумма введённых масс</span><strong>{number(summary.mass_kg / 1000, 6)} <small>т</small></strong></div>
      <div className="category-grid">{Object.entries(summary.mass_by_kind_kg).map(([kind, mass]) =>
        <span key={kind}>{loadKinds[kind] ?? kind} <b>{number(mass / 1000, 6)} т</b></span>)}</div>
      <div className="table-wrap"><table><thead><tr><th>Позиция</th><th>Масса, т</th><th>Источник массы</th><th>Координаты / танк</th></tr></thead>
        <tbody>{condition.items.map(item => <tr key={item.item_id}><td>{item.description}</td><td>{number(item.mass_kg / 1000, 6)}</td>
          <td>{item.source_reference}</td><td>{item.position ? <>{[item.position.x_m, item.position.y_m, item.position.z_m].map(coord => number(coord)).join(" / ")} м<br/><small>{item.position.position_source}</small></> : `Танк · поз. ${item.item_id}`}</td></tr>)}</tbody></table></div>
      <div className="result-note"><h3>Центр масс</h3>
        {summary.center_m ? <>
          <p>{Object.entries(summary.center_m).map(([axis, coordinate]) => `${axis[0].toUpperCase()} ${number(coordinate)} м`).join(" · ")}</p>
          {condition.coordinate_convention && <p>{condition.coordinate_convention.origin_description} · {condition.coordinate_convention.vertical_datum_description}
            {condition.coordinate_convention.source_reference && ` · ${condition.coordinate_convention.source_reference}`}</p>}
        </> : <ul>
          {!summary.coordinate_convention && <li>Условие сохранено без документированной системы координат.</li>}
          {summary.lightship_count !== 1 && <li>Требуется одна позиция «Судно порожнем».</li>}
          {summary.missing_positions.length > 0 && <li>Нет координат для позиций {summary.missing_positions.join(", ")}.</li>}
        </ul>}
        
      </div>
      <StabilityPanel vesselId={vesselId} condition={condition}/>
    </>}
  </section>;
}
