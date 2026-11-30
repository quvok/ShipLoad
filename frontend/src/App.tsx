import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { api, dimensions, vesselPath, vesselTypes, fileSize, number, type Source, type Vessel, type Revision } from "./api";
import { Documents } from "./Documents";
import { Loading, Tanks } from "./Loading";

type View = "documents" | "loading" | "tanks";
const pages: { key: View; label: string }[] = [
  { key: "documents", label: "Паспорт и PDF" }, { key: "tanks", label: "Танки" },
  { key: "loading", label: "Загрузка и расчёт" },
];

function App() {
  const [vessels, setVessels] = useState<Vessel[]>([]);
  const [selected, setSelected] = useState("");
  const [view, setView] = useState<View>("documents");
  const [connection, setConnection] = useState<"checking" | "online" | "offline">("checking");
  const [importing, setImporting] = useState(false);
  const [documentId, setDocumentId] = useState("");
  const vessel = vessels.find(item => item.id === selected);

  const refresh = useCallback(async () => {
    setConnection("checking");
    try {
      const result = await api<Vessel[]>("/vessels");
      setVessels(result);
      setSelected(current => result.some(item => item.id === current) ? current : result[0]?.id ?? "");
      setConnection("online");
    } catch { setConnection("offline"); }
  }, []);
  useEffect(() => { void refresh(); }, [refresh]);

  function completeImport(created: Vessel, source: Source) {
    setVessels(current => [created, ...current.filter(item => item.id !== created.id)]);
    setSelected(created.id);
    setDocumentId(source.id);
    setView("documents");
    setImporting(false);
  }

  return <>
    <header className="masthead"><div className="frame header-content">
      <button className="brand" onClick={() => { setImporting(false); setView("documents"); }} aria-label="ShipLoad, паспорт судна">
        <span className="brand-sign" aria-hidden="true"><i/><i/><i/></span><span>Ship<strong>Load</strong></span>
      </button>
      <div className="header-actions">
        <button className="connection" onClick={() => void refresh()} disabled={connection === "checking"} title="Проверить подключение">
          <span className={connection}/>{connection === "online" ? "SQLite подключена" : connection === "checking" ? "Подключение…" : "API недоступен · повторить"}
        </button>
        <button className="button header-button" onClick={() => setImporting(true)}>＋<span>Импорт судна</span></button>
      </div>
    </div></header>
    <main className="frame">
      {importing || !vessel ? <ImportPanel online={connection === "online"} onComplete={completeImport}
        onClose={vessel ? () => setImporting(false) : undefined}/> : <>
        <section className="vessel-header">
          <div><p className="kicker">Судно / {vesselTypes[vessel.vessel_type]}</p><h1>{vessel.name}</h1></div>
          <label className="selector">Выбрать судно<select value={selected} onChange={event => {
            setSelected(event.target.value); setDocumentId(""); setView("documents");
          }}>{vessels.map(item => <option key={item.id} value={item.id}>{item.name}</option>)}</select></label>
        </section>
        <nav className="tabs" aria-label="Разделы судна">{pages.map(item => <button key={item.key}
          aria-current={item.key === view ? "page" : undefined} onClick={() => setView(item.key)}>{item.label}</button>)}</nav>
        {view === "documents" && <VesselWorkspace key={vessel.id} vessel={vessel} initialDocument={documentId}/>}
        {view === "tanks" && <Tanks key={vessel.id} vessel={vessel}/>}
        {view === "loading" && <Loading key={vessel.id} vessel={vessel} openTanks={() => setView("tanks")}/>}
      </>}
      <footer>ShipLoad · Прототип. Для эксплуатационных решений используйте одобренную документацию и расчётные средства судна.</footer>
    </main>
  </>;
}

function VesselWorkspace({ vessel, initialDocument }: { vessel: Vessel; initialDocument: string }) {
  const [revision, setRevision] = useState<Revision>();
  const [revisionError, setRevisionError] = useState("");
  const refresh = useCallback(async (signal?: AbortSignal) => {
    try {
      const items = await api<Revision[]>(`${vesselPath(vessel.id)}/data-revisions`, { signal });
      setRevision(items.at(-1)); setRevisionError("");
    } catch (error) { if (!signal?.aborted) setRevisionError((error as Error).message); }
  }, [vessel.id]);
  useEffect(() => {
    const controller = new AbortController();
    void refresh(controller.signal);
    return () => controller.abort();
  }, [refresh]);
  return <>
    <div className="dimension-grid">{Object.entries(dimensions).map(([key, [short, label]]) => {
      const checked = revision?.values[key];
      const draft = typeof vessel[key] === "number" ? vessel[key] as number : undefined;
      const value = checked ?? draft;
      return <div className="dimension" key={key}>
        <span><b>{short}</b> {label}</span>
        <strong>{value === undefined ? "—" : number(value)} {value !== undefined && <small>м</small>}</strong>
        <span className="muted">{checked !== undefined ? `Сверено · рев. ${revision?.revision_number}` : draft !== undefined ? "Черновое значение" : "Ожидает сверки"}</span>
      </div>;
    })}</div>
    {revisionError && <p className="error" role="alert">{revisionError}</p>}
    <Documents vessel={vessel} initialDocument={initialDocument} onReview={() => void refresh()}/>
  </>;
}

function ImportPanel({ online, onComplete, onClose }: {
  online: boolean; onComplete: (vessel: Vessel, source: Source) => void; onClose?: () => void;
}) {
  const [file, setFile] = useState<File>();
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [dragging, setDragging] = useState(false);
  const chooser = useRef<HTMLInputElement>(null);

  function choose(next?: File) {
    if (!next || busy) return;
    if (!/\.pdf$/i.test(next.name) || next.size > 25 * 1024 ** 2) {
      setError("Выберите файл PDF объёмом до 25 МБ.");
      return;
    }
    setError(""); setFile(next);
    setName(next.name.replace(/\.pdf$/i, "").replace(/^информация об остойчивости[\s_—:–-]*/i, "").trim().slice(0, 120));
  }

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!file || busy || !online) return;
    const data = new FormData(event.currentTarget);
    data.set("file", file);
    setBusy(true); setError("");
    try {
      const result = await api<{ vessel: Vessel; document: Source }>("/imports", { method: "POST", body: data });
      onComplete(result.vessel, result.document);
    } catch (cause) { setError((cause as Error).message); }
    finally { setBusy(false); }
  }

  return <section className="intake">
    <div className="intake-intro">
      <div className="drafting" aria-hidden="true"><i/><i/><i/><i/><i/><i/></div>
      <div className="intake-copy"><p className="kicker">Судовая документация</p><h1>Начните<br/>с одного PDF.</h1>
        <p>Загрузите информацию об остойчивости. ShipLoad создаст карточку судна и покажет найденные параметры, таблицы и страницы для сверки.</p></div>
    </div>
    <div className="intake-form">
      <div className="section-title"><h2>Импорт судна</h2>{onClose && <button className="button quiet" onClick={onClose} disabled={busy}>Закрыть</button>}</div>
      <form onSubmit={submit}>
        <input ref={chooser} type="file" accept=".pdf,application/pdf" hidden onChange={event => {
          choose(event.target.files?.[0]); event.target.value = "";
        }}/>
        <button type="button" disabled={busy} className={dragging ? "dropzone dragging" : "dropzone"}
          onClick={() => chooser.current?.click()} onDragOver={event => { event.preventDefault(); setDragging(true); }}
          onDragLeave={() => setDragging(false)} onDrop={event => {
            event.preventDefault(); setDragging(false); choose(event.dataTransfer.files[0]);
          }}>
          <span className="document-icon" aria-hidden="true">PDF</span>
          <strong>{file ? file.name : "Выберите или перетащите PDF"}</strong>
          <span>{file ? `${fileSize(file.size)} · заменить файл` : "Один файл до 25 МБ"}</span>
        </button>
        {file && <fieldset disabled={busy} className="form-grid"><label>Название судна<input name="name" value={name} maxLength={120} onChange={event => setName(event.target.value)} placeholder="По имени файла"/></label>
          <label>Тип судна<select name="vessel_type" defaultValue="other">{Object.entries(vesselTypes).map(([key, value]) => <option key={key} value={key}>{value}</option>)}</select></label></fieldset>}
        {error && <p className="error" role="alert">{error}</p>}
        <button className="button primary full" disabled={!file || busy || !online}>{busy ? "Читаем PDF…" : "Импортировать PDF →"}</button>
        {!online && <p className="muted status-note">{busy ? "" : "Для импорта нужен запущенный локальный FastAPI."}</p>}
      </form>
    </div>
  </section>;
}
export default App;
