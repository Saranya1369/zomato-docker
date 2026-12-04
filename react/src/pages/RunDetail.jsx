import { useEffect, useState } from 'react';
import { getJson, postJson } from '../api/client.js';
import Badge from '../components/Badge.jsx';
import Dropdown from '../components/Dropdown.jsx';
import Progress from '../components/Progress.jsx';
import StatCard from '../components/StatCard.jsx';
import { dash, fmtFull, fmtShort, shortUuid, truncate } from '../utils/format.js';

const activeStatuses = ['queued', 'discovering', 'processing'];

export default function RunDetail({ id }) {
  return <RunDetailContent key={id} id={id} />;
}

function RunDetailContent({ id }) {
  const [detail, setDetail] = useState(null);
  const [notice, setNotice] = useState(null);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [refresh, setRefresh] = useState(0);
  const [retryCount, setRetryCount] = useState(0);
  const [retrying, setRetrying] = useState(false);

  useEffect(() => {
    let active = true;
    let inFlight = false;
    const load = async () => {
      if (inFlight) return;
      inFlight = true;
      try {
        const payload = await getJson(`/api/runs/${id}?page=${page}`);
        const failures = await getJson(`/api/runs/${id}/retry-restaurants`);
        if (active) {
          setDetail(payload);
          setRetryCount(failures.failed_count);
          setNotice(null);
        }
      } catch (error) {
        if (active) setNotice({ type: 'error', text: error.message });
      } finally {
        inFlight = false;
        if (active) setLoading(false);
      }
    };
    setLoading(true);
    load();
    const timer = setInterval(load, 5000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [id, page, refresh]);

  const stopRun = async () => {
    try {
      await postJson(`/api/runs/${id}/cancel`, {});
      setRefresh((value) => value + 1);
    } catch (error) {
      setNotice({ type: 'error', text: error.message });
    }
  };

  const retryRestaurants = async () => {
    setRetrying(true);
    try {
      await postJson(`/api/runs/${id}/retry-restaurants`, {});
      setRefresh((value) => value + 1);
    } catch (error) {
      setNotice({ type: 'error', text: error.message });
    } finally {
      setRetrying(false);
    }
  };

  if (!detail) return notice
    ? <ul className="messages"><li className={notice.type}>{notice.text}</li></ul>
    : <p className="muted">Loading…</p>;

  const run = detail.run;
  const isActive = activeStatuses.includes(run.status);
  const processed = (Number(run.jobs_done) || 0) + (Number(run.jobs_failed) || 0);
  const target = Math.max(Number(run.processing_target) || 0, Number(run.discovered) || 0, processed);
  const percent = target ? Math.min(100, Math.round((100 * processed) / target)) : 0;
  const running = detail.running;
  const failedJobs = detail.failed;
  const restaurantJobs = detail.jobs;
  const pagination = detail.pagination;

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

      <div style={{ marginBottom: '16px', display: 'flex', gap: '8px', alignItems: 'center', flexWrap: 'wrap' }}>
        {isActive ? (
          <button type="button" onClick={stopRun}>Stop this collection</button>
        ) : null}
        {run.details_passed ? (
          <a className="button secondary" href={`/api/runs/${run.id}/csv`}>Download CSV</a>
        ) : null}
        {retryCount > 0 ? (
          <button type="button" disabled={retrying || run.cancel_requested} onClick={retryRestaurants}>
            {retrying ? 'Queueing…' : `Retry Failed Restaurants (${retryCount})`}
          </button>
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
        <StatCard label="Jobs awaiting manual retry" value={run.jobs_failed} />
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
          Waiting for dispatch or an available worker. Start Beat, the dispatcher, and scraping workers with{' '}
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
                  <td>{job.restaurant_id ? <a href={`#/restaurants/${job.restaurant_id}?run=${id}`}>{job.restaurant_name || job.kind}</a> : job.kind}</td>
                  <td><code>{truncate(job.error, 300)}</code></td>
                </tr>
              ))}
            </tbody>
          </table>
        </Dropdown>
      ) : null}

      <Dropdown title={`Total restaurants in this run (${pagination.total})`} open>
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
                          : ['pending', 'queued'].includes(job.status) ? 'pending' : 'in_progress';
                  return (
                    <tr key={job.id}>
                      <td>
                        <a href={`#/restaurants/${job.restaurant_id}?run=${id}`}>
                          {job.restaurant_name || job.restaurant_url}
                        </a>
                      </td>
                      <td><code>{dash(job.zomato_restaurant_id)}</code></td>
                       <td><code>{shortUuid(run.run_uuid)}</code></td>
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
        {pagination.total > 0 && (
          <nav aria-label="Restaurant pagination" aria-busy={loading} style={{ display: 'flex', gap: '12px', alignItems: 'center', flexWrap: 'wrap', padding: '12px 16px' }}>
            <button type="button" disabled={loading || !pagination.has_previous} onClick={() => setPage(pagination.page - 1)}>Previous</button>
            <span className="muted" role="status">
              {loading ? 'Loading restaurants…' : `${pagination.start}–${pagination.end} of ${pagination.total} restaurants · Page ${pagination.page} of ${pagination.total_pages}`}
            </span>
            <button type="button" disabled={loading || !pagination.has_next} onClick={() => setPage(pagination.page + 1)}>Next</button>
          </nav>
        )}
      </Dropdown>
    </>
  );
}
