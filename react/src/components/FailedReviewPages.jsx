import { useEffect, useState } from 'react';
import { getJson, postJson } from '../api/client.js';
import Badge from './Badge.jsx';

export default function FailedReviewPages({ restaurantId, runId, onFinished }) {
  const [runs, setRuns] = useState([]);
  const [selectedRun, setSelectedRun] = useState(runId || '');
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [refresh, setRefresh] = useState(0);

  useEffect(() => {
    if (data?.job_status === 'done' || data?.job_status === 'failed') onFinished();
  }, [data?.job_status, onFinished]);

  useEffect(() => {
    let active = true;
    getJson(`/api/restaurants/${restaurantId}/failure-runs`).then((items) => {
      if (!active) return;
      setRuns(items);
      if (!runId && items.length === 1) setSelectedRun(String(items[0].run_id));
    }).catch((err) => { if (active) setError(err.message); });
    return () => { active = false; };
  }, [restaurantId, runId]);

  useEffect(() => {
    if (!selectedRun) return;
    let active = true;
    let inFlight = false;
    setData(null);
    const load = async () => {
      if (inFlight) return;
      inFlight = true;
      try {
        const result = await getJson(`/api/runs/${selectedRun}/restaurants/${restaurantId}/retry-reviews`);
        if (active) setData(result);
      } catch (err) {
        if (active) setError(err.message);
      } finally { inFlight = false; }
    };
    load();
    const timer = setInterval(load, 5000);
    return () => { active = false; clearInterval(timer); };
  }, [restaurantId, selectedRun, refresh]);

  const retry = async () => {
    setBusy(true);
    setError('');
    try {
      await postJson(`/api/runs/${selectedRun}/restaurants/${restaurantId}/retry-reviews`, {});
      setRefresh((value) => value + 1);
    } catch (err) { setError(err.message); }
    finally { setBusy(false); }
  };

  const failedCount = data?.pages.filter((page) => page.status === 'failed').length || 0;
  return <section className="card" style={{ marginBottom: '12px' }}>
    <h2>Failed review pages</h2>
    {!runId && <label>Scraping request: <select value={selectedRun} onChange={(event) => { setData(null); setSelectedRun(event.target.value); }}>
      <option value="">Select a run</option>
      {runs.map((run) => <option key={run.run_id} value={run.run_id}>Run #{run.run_id} — {run.run_uuid}</option>)}
    </select></label>}
    {error && <p className="error">{error}</p>}
    {data && <>
      <p>Run <a href={`#/runs/${data.run_id}`}>#{data.run_id}</a> · Request UUID: <code>{data.run_uuid}</code> · Job #{data.job_id}</p>
      <button type="button" onClick={retry} disabled={busy || !failedCount || data.job_status !== 'failed'}>
        {busy ? 'Queueing…' : `Retry Failed Review Pages (${failedCount})`}
      </button>
      {data.pages.length ? <table>
        <thead><tr><th>Page</th><th>Status</th><th>Retry attempts</th><th>Error</th></tr></thead>
        <tbody>{data.pages.map((page) => <tr key={page.id}>
          <td>{page.page_number}</td><td><Badge value={page.status} /></td><td>{page.retry_count}</td><td>{page.error_message || '—'}</td>
        </tr>)}</tbody>
      </table> : <p className="muted">No failed review pages recorded for this run.</p>}
    </>}
    {!selectedRun && !runs.length && <p className="muted">No review-page failures recorded.</p>}
  </section>;
}
