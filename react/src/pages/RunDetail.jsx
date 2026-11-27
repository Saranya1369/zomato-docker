import { useEffect, useState } from 'react';
import { getJson, postJson } from '../api/client.js';
import Badge from '../components/Badge.jsx';
import Dropdown from '../components/Dropdown.jsx';
import Progress from '../components/Progress.jsx';
import StatCard from '../components/StatCard.jsx';
import { dash, fmtFull, fmtShort, shortUuid, truncate } from '../utils/format.js';

const activeStatuses = ['queued', 'discovering', 'processing'];

export default function RunDetail({ id }) {
  const [detail, setDetail] = useState(null);
  const [notice, setNotice] = useState(null);

  const load = async () => {
    try {
      setDetail(await getJson(`/api/runs/${id}`));
    } catch (error) {
      setNotice({ type: 'error', text: error.message });
    }
  };

  useEffect(() => {
    load();
    const timer = setInterval(load, 5000);
    return () => clearInterval(timer);
  }, [id]);

  const stopRun = async () => {
    try {
      await postJson(`/api/runs/${id}/cancel`, {});
      await load();
    } catch (error) {
      setNotice({ type: 'error', text: error.message });
    }
  };

  if (!detail) return <p className="muted">Loading…</p>;

  const run = detail.run;
  const isActive = activeStatuses.includes(run.status);
  const processed = (Number(run.jobs_done) || 0) + (Number(run.jobs_failed) || 0);
  const target = Math.max(Number(run.processing_target) || 0, Number(run.discovered) || 0, processed);
  const percent = target ? Math.min(100, Math.round((100 * processed) / target)) : 0;
  const running = detail.jobs.filter((job) => job.status === 'running');
  const failedJobs = detail.jobs.filter((job) => job.status === 'failed');
  const restaurantJobs = detail.jobs.filter((job) => job.kind !== 'discover');

  return (
    <>
      <h1>
        {run.city || run.city_requested} <Badge value={run.status} />
      </h1>
      <p className="muted">
        Run #{run.id} · UUID <code>{run.run_uuid}</code> · requested "{run.city_requested}"
        {run.location_id ? (
          <> · Location: <a href="#/"><code>{run.location_id}</code></a></>
        ) : null}
        {' · '}started {fmtFull(run.created_at)}
        {run.finished_at ? ` · finished ${fmtShort(run.finished_at, true)}` : ''}
        {isActive ? ' · refreshing every 5s' : ''}
      </p>

      {notice ? <ul className="messages"><li className={notice.type}>{notice.text}</li></ul> : null}

      <div style={{ marginBottom: '16px' }}>
        {isActive ? (
          <button type="button" onClick={stopRun} style={{ marginRight: '8px' }}>Stop this collection</button>
        ) : null}
        {run.details_passed ? (
          <a className="button secondary" href={`/api/runs/${run.id}/csv`}>Download CSV</a>
        ) : null}
      </div>

      {run.error ? <pre className="error">{run.error}</pre> : null}

      <div className="card" style={{ marginBottom: '12px' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between' }}>
          <strong>Progress</strong>
          <span>{processed} / {target} restaurants · {percent}%</span>
        </div>
        <div style={{ marginTop: '8px' }}><Progress value={percent} /></div>
      </div>

      <div className="grid">
        <StatCard label="Restaurants found" value={run.discovered} />
        <StatCard label="Zomato reported total" value={run.api_reported_total} />
        <StatCard label="URLs stored for city" value={run.urls_stored} />
        <StatCard label="Details passed" value={run.details_passed} />
        <StatCard label="Details failed" value={run.details_failed} />
        <StatCard label="Jobs failed after retries" value={run.jobs_failed} />
        <StatCard label="Reviews saved" value={run.reviews_saved} />
        <StatCard label="Reviews complete / none" value={`${run.reviews_completed} / ${run.reviews_no_reviews}`} />
        <StatCard label="Reviews partial / failed" value={`${run.reviews_partial} / ${run.reviews_failed}`} />
      </div>

      {running.length ? (
        <Dropdown title={`Workers right now (${running.length})`} open>
          <table>
            <thead><tr><th>Worker</th><th>Job</th><th>Stage</th></tr></thead>
            <tbody>
              {running.map((job) => (
                <tr key={job.id}>
                  <td>{dash(job.worker)}</td>
                  <td>{job.restaurant_name || (job.kind === 'discover' ? 'Discover URLs' : 'Restaurant')}</td>
                  <td>{dash(job.stage)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </Dropdown>
      ) : isActive ? (
        <p className="muted">
          Waiting for a worker. Start one with
          <code>./workers/run_worker.sh</code>.
        </p>
      ) : null}

      {failedJobs.length ? (
        <Dropdown title={`Failed jobs (${failedJobs.length})`} open>
          <table>
            <thead><tr><th>Job</th><th>Error</th></tr></thead>
            <tbody>
              {failedJobs.map((job) => (
                <tr key={job.id}>
                  <td>{job.restaurant_name || job.kind}</td>
                  <td><code>{truncate(job.error, 300)}</code></td>
                </tr>
              ))}
            </tbody>
          </table>
        </Dropdown>
      ) : null}

      <Dropdown title={`Total restaurants in this run (${run.processing_target || run.discovered || run.urls_stored || restaurantJobs.length})`} open>
        {restaurantJobs.length ? (
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Name</th><th>Zomato ID</th><th>Request ID</th><th>Job</th><th>Rating</th><th>Cuisine</th>
                  <th>Phone</th><th>Address</th><th>Hours</th><th>Reviews</th>
                </tr>
              </thead>
              <tbody>
                {restaurantJobs.map((job) => {
                  const reviewBadge = job.review_status === 'complete' ? 'completed'
                    : String(job.review_status || '').includes('partial') ? 'partial'
                      : job.review_status === 'failed' ? 'failed'
                        : job.review_status === 'cancelled' ? 'cancelled'
                          : job.status === 'queued' ? 'pending' : 'in_progress';
                  return (
                    <tr key={job.id}>
                      <td>
                        <a href={`#/restaurants/${job.restaurant_id}`}>
                          {job.restaurant_name || job.restaurant_url}
                        </a>
                      </td>
                      <td><code>{dash(job.zomato_restaurant_id)}</code></td>
                      <td><code>{shortUuid(job.request_id || run.run_uuid)}</code></td>
                      <td><Badge value={job.status} /></td>
                      <td>{dash(job.rating)}</td>
                      <td>{dash(job.cuisine)}</td>
                      <td>{dash(job.mobile_number)}</td>
                      <td>{dash(job.address)}{job.postal_code ? ` (${job.postal_code})` : ''}</td>
                      <td>{dash(truncate(job.opening_hours, 60))}</td>
                      <td>{job.saved_reviews} <Badge value={reviewBadge} /></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="muted" style={{ padding: '12px 16px', margin: 0 }}>No restaurants queued yet.</p>
        )}
      </Dropdown>
    </>
  );
}
