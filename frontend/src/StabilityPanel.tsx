import { useEffect, useRef, useState, type FormEvent } from "react";
import { api, number, pdfLink, post, vesselPath, type ConditionDetail, type Source } from "./api";

type Booklet = {
  sha256: string;
  model: {
    lbp: { value: number; page: number } | null;
    lightship: { mass_t: number; x_m: number; y_m: number; z_m: number; page: number } | null;
    hydrostatics: { row_count: number; issues: { page: number; reason: string }[] };
    kn_tables: { page: number; trim_m: number }[];
    kn_issues: { page: number; reason: string }[];
    virtual_kg_pages: number[];
  };
};
type Estimate = {
  displacement_t: number;
  center_m: { x_m: number; y_m: number; z_m: number };
  drafts: {
    fore_moulded_m: number; aft_moulded_m: number; fore_extreme_m: number;
    aft_extreme_m: number; trim_by_stern_m: number;
  };
  gm: { gm_corrected_m: number; gm_uncorrected_m: number; fsc_m: number };
  gz: { angle_deg: number; kn_m: number; gz_starboard_m: number; gz_port_m: number }[] | null;
  gz_issue: string | null;
};

export function StabilityPanel({ vesselId, condition }: { vesselId: string; condition: ConditionDetail }) {
  const [documents, setDocuments] = useState<Source[]>([]);
  const [sourceId, setSourceId] = useState("");
  const [error, setError] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    api<Source[]>(`${vesselPath(vesselId)}/documents`, { signal: controller.signal }).then(sources => {
      setDocuments(sources);
      setSourceId(sources[0]?.id ?? "");
    }).catch((cause: Error) => { if (!controller.signal.aborted) setError(cause.message); });
    return () => controller.abort();
  }, [vesselId]);
  return <section className="result-note">
    <h3>Предварительная осадка и остойчивость</h3>
    {error && <p className="error" role="alert">{error}</p>}
    {documents.length === 0 ? <p>Для расчёта загрузите судовую информацию об остойчивости.</p> : <>
      <label className="reviewer">Расчётный документ<select value={sourceId} onChange={event => setSourceId(event.target.value)}>
        {documents.map(source => <option key={source.id} value={source.id}>{source.original_filename}</option>)}
      </select></label>
      {sourceId && <BookletCalculation key={sourceId} sourceId={sourceId} condition={condition}/>}
    </>}
  </section>;
}

function BookletCalculation({ sourceId, condition }: { sourceId: string; condition: ConditionDetail }) {
  const [booklet, setBooklet] = useState<Booklet>();
  const [result, setResult] = useState<Estimate>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const needsManualFsm = condition.items.some(item => item.tank_id && !item.sounding_snapshot);
  const hasLightship = condition.items.some(item => item.kind === "lightship");

  async function readBooklet() {
    setBusy(true);
    setError("");
    try { setBooklet(await api<Booklet>(`/documents/${encodeURIComponent(sourceId)}/booklet-model`)); }
    catch (cause) { setError((cause as Error).message); }
    finally { setBusy(false); }
  }
  async function calculate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!booklet || busy) return;
    const form = new FormData(event.currentTarget);
    const rawMoment = String(form.get("fsm") ?? "");
    setError(""); setResult(undefined); setBusy(true);
    try {
      const estimate = await post<Estimate>(`/loading-conditions/${encodeURIComponent(condition.id)}/stability-estimate`, {
        document_id: sourceId, reviewed_sha256: booklet.sha256,
        confirm_coordinate_reference: form.get("reference") === "on",
        include_booklet_lightship: !hasLightship && form.get("lightship") === "on",
        booklet_tcg_positive: form.get("booklet_tcg") || null,
        water: form.get("water"),
        free_surface_moment_tm: rawMoment === "" ? null : Number(rawMoment),
        free_surface_source: String(form.get("fsm_source") ?? "").trim() || null,
      });
      setResult(estimate);
    } catch (cause) { setError((cause as Error).message); }
    finally { setBusy(false); }
  }
  const model = booklet?.model;
  const link = (page: number) => <a href={pdfLink(sourceId, page)} target="_blank" rel="noreferrer">стр. {page} ↗</a>;

  return <>
    {error && <p className="error" role="alert">{error}</p>}
    {!model ? <button type="button" className="button outline" disabled={busy} onClick={() => void readBooklet()}>
      {busy ? "Читаем расчётные таблицы…" : "Открыть расчётные данные"}
    </button> : <>
      <ul>
        <li>{model.lbp ? <>LBP {number(model.lbp.value)} м · {link(model.lbp.page)}</> : "Однозначное LBP не найдено."}</li>
        <li>{model.lightship ? <>Порожнее судно {number(model.lightship.mass_t)} т · {link(model.lightship.page)}</> : "Масса порожнего судна не извлечена."}</li>
        <li>Гидростатика: {model.hydrostatics.row_count} строк · <a href={pdfLink(sourceId)} target="_blank" rel="noreferrer">Оригинал ↗</a></li>
        <li>Таблицы KN: {model.kn_tables.length} {model.kn_tables.map(table => <span key={table.page}> · {link(table.page)}</span>)}</li>
        {[...model.hydrostatics.issues, ...model.kn_issues].map((issue, index) => <li key={index}>{link(issue.page)} · {issue.reason}</li>)}
      </ul>
      <form onSubmit={calculate} onChange={() => setResult(undefined)}>
        <label className="reviewer">Вода<select name="water" defaultValue="sea"><option value="sea">Морская (по таблице S.W.)</option>
          <option value="fresh">Пресная (по таблице F.W.)</option></select></label>
        {!hasLightship && model.lightship && <>
          <label className="check"><input type="checkbox" name="lightship" required/>Добавить сверенную массу и координаты порожнего судна из PDF</label>
          <label className="reviewer">Положительное направление TCG в PDF<select name="booklet_tcg" defaultValue="" required>
            <option value="">Выберите по данным судовой книги</option><option value="port">На левый борт</option>
            <option value="starboard">На правый борт</option></select></label>
        </>}
        <div className="form-grid">
          <label>Момент свободных поверхностей для нагрузок без калибровки, т·м<input name="fsm" type="number" min="0" step="any" required={needsManualFsm}/></label>
          <label>Источник момента<input name="fsm_source" required={needsManualFsm} minLength={3} maxLength={500}/></label>
        </div>
        <label className="check"><input type="checkbox" name="reference" required/>
          Сверил исходные данные. X задан в нос от AP, Y вправо, Z вверх от BL.</label>
        <button type="submit" className="button primary" disabled={busy || !model.lbp || !model.hydrostatics.row_count}>
          {busy ? "Рассчитываем…" : "Оценить осадку и остойчивость"}
        </button>
      </form>
    </>}
    {result && <div aria-live="polite">
      <p>Водоизмещение {number(result.displacement_t)} т · дифферент на корму {number(result.drafts.trim_by_stern_m)} м</p>
      <div className="table-wrap"><table><thead><tr><th>Осадка, м</th><th>Нос (FP)</th><th>Корма (AP)</th></tr></thead><tbody>
        <tr><td>Теоретическая</td><td>{number(result.drafts.fore_moulded_m)}</td><td>{number(result.drafts.aft_moulded_m)}</td></tr>
        <tr><td>Габаритная</td><td>{number(result.drafts.fore_extreme_m)}</td><td>{number(result.drafts.aft_extreme_m)}</td></tr>
      </tbody></table></div>
      <p>GM {number(result.gm.gm_uncorrected_m)} м · поправка {number(result.gm.fsc_m)} м · GM с поправкой {number(result.gm.gm_corrected_m)} м</p>
      {result.gz_issue && <p>{result.gz_issue}</p>}
      {result.gz && <><GzChart points={result.gz}/><div className="table-wrap"><table><caption>Плечи GZ по углам крена</caption>
        <thead><tr><th>Угол, °</th><th>GZ на правый борт, м</th><th>GZ на левый борт, м</th></tr></thead><tbody>
        {result.gz.map(point => <tr key={point.angle_deg}><td>{number(point.angle_deg)}</td>
          <td>{number(point.gz_starboard_m)}</td><td>{number(point.gz_port_m)}</td></tr>)}</tbody></table></div></>}
      <p>Предварительная модель. Пригодность загрузки для рейса требует расчёта на одобренном судовом приборе.</p>
    </div>}
  </>;
}

function GzChart({ points }: { points: NonNullable<Estimate["gz"]> }) {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current;
    const ctx = canvas?.getContext("2d");
    if (!canvas || !ctx || points.length === 0) return;
    const left = 52, right = 588, top = 13, bottom = 188;
    const fields = ["gz_starboard_m", "gz_port_m"] as const;
    const values = points.flatMap(point => fields.map(field => point[field]));
    const minimum = Math.min(0, ...values);
    const maximum = Math.max(0.1, ...values);
    const maxAngle = Math.max(1, ...points.map(point => point.angle_deg));
    const x = (angle: number) => left + (right - left) * angle / maxAngle;
    const y = (gz: number) => bottom - (bottom - top) * (gz - minimum) / (maximum - minimum);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.font = "13px system-ui";
    ctx.fillStyle = "#44515b";
    ctx.strokeStyle = "#a0aab2";
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(left, top);
    ctx.lineTo(left, bottom);
    ctx.moveTo(left, y(0));
    ctx.lineTo(right, y(0));
    ctx.stroke();
    ctx.fillText("GZ, м", 2, 12);
    ctx.fillText("Крен, °", 531, 213);
    ctx.fillText(number(maximum, 2), 4, top + 13);
    ctx.fillText(number(minimum, 2), 4, bottom);
    ctx.fillText(number(maxAngle), right - 21, bottom + 14);
    fields.forEach((field, index) => {
      ctx.strokeStyle = index === 0 ? "#02766b" : "#ac471b";
      ctx.setLineDash(index === 0 ? [] : [6, 4]);
      ctx.lineWidth = 2.5;
      ctx.beginPath();
      for (const [i, point] of points.entries()) {
        if (i === 0) ctx.moveTo(x(point.angle_deg), y(point[field]));
        else ctx.lineTo(x(point.angle_deg), y(point[field]));
      }
      ctx.stroke();
    });
  }, [points]);
  return <figure style={{ margin: "1rem 0" }}>
    <canvas ref={ref} width={610} height={220} style={{ width: "100%", maxWidth: 610 }} aria-hidden="true"/>
    <figcaption>Правый борт — сплошная линия, левый — пунктир. Значения приведены в таблице.</figcaption>
  </figure>;
}
