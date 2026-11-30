import { useEffect, useRef, useState } from "react";
import { api, dimensions, fileSize, number, pdfLink, post, vesselPath, type Candidate, type Report, type Source, type Vessel } from "./api";

export function Documents({ vessel, initialDocument, onReview }: {
  vessel: Vessel; initialDocument: string; onReview: () => void;
}) {
  const [sources, setSources] = useState<Source[]>();
  const [selected, setSelected] = useState(initialDocument);
  const [reviewer, setReviewer] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const chooser = useRef<HTMLInputElement>(null);
  const path = `${vesselPath(vessel.id)}/documents`;
  useEffect(() => {
    const controller = new AbortController();
    api<Source[]>(path, { signal: controller.signal }).then(list => {
      setSources(list);
      setSelected(current => list.some(item => item.id === current) ? current : list[0]?.id ?? "");
    }).catch((cause: Error) => { if (!controller.signal.aborted) setError(cause.message); });
    return () => controller.abort();
  }, [path, attempt]);

  async function upload(file?: File) {
    if (!file || busy) return;
    setBusy(true); setError("");
    const data = new FormData();
    data.set("file", file); data.set("document_type", "other");
    try {
      const source = await api<Source>(path, { method: "POST", body: data });
      setSources(current => [source, ...(current ?? [])]); setSelected(source.id);
    } catch (cause) { setError((cause as Error).message); }
    finally { setBusy(false); }
  }

  const active = sources?.find(item => item.id === selected);
  return <div className="workspace-grid">
    <aside className="card source-list"><div className="card-body">
      <h2>Документы</h2>
      <input type="file" ref={chooser} accept=".pdf,application/pdf" hidden onChange={event => {
        void upload(event.target.files?.[0]); event.target.value = "";
      }}/>
      <button className="button outline full" disabled={busy} onClick={() => chooser.current?.click()}>{busy ? "Читаем PDF…" : "＋ Добавить PDF"}</button>
      {error && <p className="error" role="alert">{error} <button className="link" onClick={() => { setError(""); setAttempt(value => value + 1); }}>Обновить список</button></p>}
      {sources?.length === 0 && <p className="muted">У этого судна пока нет документов.</p>}
      {!sources && !error && <p className="muted" role="status">Загружаем список…</p>}
      <div className="file-list">{sources?.map(source => <button key={source.id} className="file-row"
        aria-current={source.id === selected ? "true" : undefined} onClick={() => setSelected(source.id)}>
        <span className="document-icon small" aria-hidden="true">PDF</span>
        <span><strong>{source.original_filename}</strong><small>{fileSize(source.size_bytes)} · {source.candidate_count} знач.</small></span>
      </button>)}</div>
    </div></aside>
    {active ? <Review key={active.id} source={active} reviewer={reviewer} setReviewer={setReviewer} onReview={onReview}/> :
      <section className="card card-body empty"><h2>Отчёт по документу</h2><p>Выберите PDF из списка или добавьте первый документ.</p></section>}
  </div>;
}

function Review({ source, reviewer, setReviewer, onReview }: {
  source: Source; reviewer: string; setReviewer: (name: string) => void; onReview: () => void;
}) {
  const [report, setReport] = useState<Report>();
  const [candidates, setCandidates] = useState<Candidate[]>();
  const [reportError, setReportError] = useState("");
  const [reviewError, setReviewError] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [saving, setSaving] = useState<number>();
  const [values, setValues] = useState<Record<number, string>>({});
  const path = `/documents/${encodeURIComponent(source.id)}`;

  useEffect(() => {
    const controller = new AbortController();
    api<{ report: Report }>(`${path}/report`, { signal: controller.signal }).then(data => setReport(data.report))
      .catch((cause: Error) => { if (!controller.signal.aborted) setReportError(cause.message); });
    api<{ candidates: Candidate[] }>(`${path}/candidates`, { signal: controller.signal }).then(data => setCandidates(data.candidates))
      .catch((cause: Error) => { if (!controller.signal.aborted) setReviewError(cause.message); });
    return () => controller.abort();
  }, [path, attempt]);

  async function decide(item: Candidate, decision: "APPROVE" | "REJECT") {
    if (saving !== undefined) return;
    const index = item.candidate_index;
    const value = Number(values[index] ?? item.value);
    if (reviewer.trim().length < 2 || (decision === "APPROVE" && (!Number.isFinite(value) || value <= 0))) {
      setReviewError("Укажите имя проверяющего и положительное значение для подтверждения."); return;
    }
    setSaving(index); setReviewError("");
    try {
      const result = await post<{ decision: string; revision_number: number | null; approved_value: number | null }>(
        `${path}/candidates/${index}/decision`, {
          decision, reviewer_label: reviewer.trim(), ...(decision === "APPROVE" ? { approved_value: value } : {}),
        });
      setCandidates(current => current?.map(entry => entry.candidate_index === index ? {
        ...entry, review_status: decision, decision: { reviewer_label: reviewer.trim(),
          revision_number: result.revision_number, approved_value: result.approved_value ?? (decision === "APPROVE" ? value : null) },
      } : entry));
      onReview();
      setAttempt(current => current + 1);
    } catch (cause) { setReviewError((cause as Error).message); }
    finally { setSaving(undefined); }
  }

  return <section className="card review">
    <div className="card-body">
      <div className="section-title"><div><p className="kicker">Отчёт по документу</p><h2>{source.original_filename}</h2></div>
        <a className="button outline" href={pdfLink(source.id)} target="_blank" rel="noreferrer">Оригинал ↗</a></div>
      {report && <div className="stats">
        <div><strong>{report.page_count}</strong><span>Страниц в PDF</span></div>
        <div><strong>{report.pages_with_text}</strong><span>С текстовым слоем</span></div>
        <div><strong>{report.pages_without_text.length}</strong><span>Без текстового слоя</span></div>
      </div>}
      {reportError && <p className="error" role="alert">{reportError} <button className="link" onClick={() => {
        setReportError(""); setReviewError(""); setAttempt(value => value + 1);
      }}>Повторить</button></p>}
      <div className="section-title separated"><h3>Сверка параметров</h3>
        {candidates && candidates.length > 0 && <span className="status-pill">{candidates.filter(item => item.review_status === "PENDING").length} к сверке</span>}
      </div>
      {reviewError && <p className="error" role="alert">{reviewError}</p>}
      {candidates === undefined && !reviewError && <p className="muted" role="status">Получаем параметры…</p>}
      {candidates?.length === 0 && <p className="muted">{source.extraction_status === "OCR_REQUIRED"
        ? "В PDF нет текстового слоя. Для чтения сканов нужен OCR." : "Автоматическое извлечение не нашло размерений. Сверьте нужные значения в оригинале."}</p>}
      {candidates && candidates.length > 0 && <>
        <label className="reviewer">Проверяющий<input value={reviewer} maxLength={80} onChange={event => setReviewer(event.target.value)} placeholder="Имя или должность"/></label>
        <div className="candidate-list">{candidates.map(item => <article className="candidate" key={item.candidate_index}>
          <div><strong>{dimensions[item.field]?.join(" · ") ?? item.field}</strong>
            <p>{item.matched_text}</p><a href={pdfLink(source.id, item.page)} target="_blank" rel="noreferrer">Страница {item.page} ↗</a></div>
          {item.review_status === "PENDING" ? <div className="candidate-input">
            <label>Значение, {item.unit}<input type="number" step="any" min="0" aria-label={`Значение ${dimensions[item.field]?.[0] ?? item.field}, ${item.unit}`}
              value={values[item.candidate_index] ?? item.value} onChange={event => {
                const value = event.target.value; setValues(current => ({ ...current, [item.candidate_index]: value }));
              }}/></label>
            <div className="row-buttons"><button className="button outline" disabled={saving !== undefined} onClick={() => void decide(item, "APPROVE")}>Подтвердить</button>
            <button className="button quiet" disabled={saving !== undefined} onClick={() => void decide(item, "REJECT")}>Отклонить</button></div>
          </div> : <div className="candidate-result"><strong>{item.review_status === "APPROVE"
            ? `${number(item.decision?.approved_value ?? item.value)} ${item.unit} · подтверждено` : "Отклонено"}</strong>
            <small>{item.decision?.reviewer_label}{item.decision?.revision_number ? ` · рев. ${item.decision.revision_number}` : ""}</small></div>}
        </article>)}</div>
      </>}
      {!report && !reportError && <p className="muted" role="status">Анализируем разделы и таблицы PDF…</p>}
      {report && <ReportSections report={report} id={source.id}/>}
    </div>
  </section>;
}

function ReportSections({ report, id }: { report: Report; id: string }) {
  const tables = report.table_analysis;
  return <>
    <div className="section-title separated"><h3>Что найдено в PDF</h3></div>
    {Object.entries(report.sections).map(([key, section]) => <details key={key}>
      <summary>{section.label}<span>{section.evidence_count ? `Найдено: ${section.evidence_count}` :
        section.status === "OCR_REQUIRED" ? "Проверить сканы" : "Без совпадений"}</span></summary>
      <p>{section.note}</p>
      {section.evidence.map((entry, index) => <p key={index}><a href={pdfLink(id, entry.page)} target="_blank" rel="noreferrer">Стр. {entry.page} ↗</a> · {entry.excerpt}</p>)}
    </details>)}
    {report.pages_without_text.length > 0 && <details><summary>Страницы без текстового слоя<span>{report.pages_without_text.length}</span></summary>
      <p className="page-links">{report.pages_without_text.map(page => <a key={page} href={pdfLink(id, page)} target="_blank" rel="noreferrer">{page}</a>)}</p>
    </details>}
    {tables && <details><summary>Табличные фрагменты<span>{tables.tables_found}</span></summary>
      <p>{tables.note}</p>
      <p>Проверено страниц: {tables.pages_checked.join(", ") || "—"}</p>
      {!!tables.pages_skipped_by_limit.length && <p>Пропущены по лимиту: {tables.pages_skipped_by_limit.join(", ")}</p>}
      {!!tables.pages_skipped_complex?.length && <p>Сложные страницы: {tables.pages_skipped_complex.join(", ")}</p>}
      {tables.page_errors.map((item, index) => <p key={index}>Стр. {item.page ?? "—"} · {item.error}</p>)}
      {tables.tables.map((table, index) => <section key={index}>
        <h4><a href={pdfLink(id, table.page)} target="_blank" rel="noreferrer">Стр. {table.page} ↗</a> · {table.label}</h4>
        <div className="table-wrap"><table><tbody>{table.rows.map((row, rowIndex) => <tr key={rowIndex}>{row.map((cell, cellIndex) => <td key={cellIndex}>{cell || "—"}</td>)}</tr>)}</tbody></table></div>
        <p>{table.note}</p>
      </section>)}
    </details>}
  </>;
}
