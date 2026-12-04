import { useEffect, useState } from 'react';
import { getJson } from '../api/client.js';
import Badge from '../components/Badge.jsx';
import Dropdown from '../components/Dropdown.jsx';
import StatCard from '../components/StatCard.jsx';
import { dash, fmtShort, fmtTime, kindLabel, shortUuid, truncate } from '../utils/format.js';

const RunLink = ({ id }) => <a href={`#/runs/${id}`}>#{id}</a>;

const RestaurantLink = ({ job }) => (
  job.restaurant_id
    ? <a href={`#/restaurants/${job.restaurant_id}`}>{job.restaurant_name || job.restaurant_url}</a>
    : '–'
);

const restaurantField = (job, value) => (job.restaurant_id ? value : dash());

const RestaurantHeaders = () => (
  <><th>City</th><th>Review status</th><th>Reviews saved</th></>
);

const RestaurantFields = ({ job }) => (
  <>
    <td className="muted">{restaurantField(job, dash(job.restaurant_city))}</td>
    <td>
      {job.restaurant_id
        ? <Badge value={job.review_status === 'complete' ? 'completed' : job.review_status} />
        : dash()}
    </td>
    <td>{restaurantField(job, dash(job.saved_reviews))}</td>
  </>
);

export default function Jobs() {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');

  const load = async () => {
    try {
      setData(await getJson('/api/queue?limit=50'));
      setError('');
    } catch (requestError) {
      setError(requestError.message);
    }
  };

  useEffect(() => {
    load();
    const timer = setInterval(load, 5000);
    return () => clearInterval(timer);
  }, []);

  if (!data) return <p className="muted">Loading…</p>;

  const counts = data.counts || {};
  const kinds = data.by_kind || {};
  const isRefreshing = ['pending', 'queued', 'running'].some((status) => Number(counts[status] || 0) > 0);

  return (
    <>
      <h1>Queue &amp; Workers</h1>
      <p className="muted">Built-in dashboard {isRefreshing ? 'Refreshing every 5s.' : ''}</p>
      {error ? <ul className="messages"><li className="error">{error}</li></ul> : null}

      <div className="grid">
        <StatCard label="Pending dispatch" value={counts.pending || 0} />
        <StatCard label="Queued" value={counts.queued || 0} />
        <StatCard label="Running" value={counts.running || 0} />
        <StatCard label="Success" value={counts.done || 0} />
        <StatCard label="Failed" value={counts.failed || 0} />
        <StatCard label="Active workers" value={data.active_workers.length} />
        <StatCard label="Discover jobs" value={kinds.discover || 0} />
        <StatCard label="Restaurant jobs" value={kinds.restaurant || 0} />
      </div>

      {data.active_runs.length ? (
        <Dropdown title={`Active runs (${data.active_runs.length})`} open>
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>Run</th><th>UUID</th><th>City</th><th>Status</th>
                  <th>Progress</th><th>Details ok / failed</th><th>Reviews saved</th>
                </tr>
              </thead>
              <tbody>
                {data.active_runs.map((run) => (
                  <tr key={run.id}>
                    <td><RunLink id={run.id} /></td>
                    <td><code>{shortUuid(run.run_uuid)}</code></td>
                    <td>{run.city || run.city_requested}</td>
                    <td><Badge value={run.status} /></td>
                    <td>{(Number(run.jobs_done) || 0) + (Number(run.jobs_failed) || 0)} / {run.processing_target}</td>
                    <td>{run.details_passed} / {run.details_failed}</td>
                    <td>{run.reviews_saved}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Dropdown>
      ) : null}

      <Dropdown
        title={
          <>Running jobs ({data.running.length}){data.active_workers.length ? ` — workers: ${data.active_workers.join(', ')}` : ''}</>
        }
        open
      >
        {data.running.length ? (
          <div className="scroll">
            <table>
              <thead>
                <tr><th>ID</th><th>Run</th><th>Kind</th><th>Worker</th><th>Stage</th><th>Restaurant</th><RestaurantHeaders /><th>Started</th></tr>
              </thead>
              <tbody>
                {data.running.map((job) => (
                  <tr key={job.id}>
                    <td>{job.id}</td>
                    <td><RunLink id={job.run_id} /></td>
                    <td>{kindLabel(job.kind)}</td>
                    <td><code>{dash(job.worker)}</code></td>
                    <td>{dash(job.stage)}</td>
                    <td><RestaurantLink job={job} /></td>
                    <RestaurantFields job={job} />
                    <td className="muted">{fmtTime(job.started_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="muted" style={{ padding: '12px 16px', margin: 0 }}>No jobs running.</p>
        )}
      </Dropdown>

      <Dropdown title={`Queued jobs (showing ${data.queued.length} of ${counts.queued || 0})`} open={data.queued.length > 0}>
        {data.queued.length ? (
          <div className="scroll">
            <table>
              <thead><tr><th>ID</th><th>Run</th><th>Kind</th><th>Restaurant</th><RestaurantHeaders /><th>Created</th></tr></thead>
              <tbody>
                {data.queued.map((job) => (
                  <tr key={job.id}>
                    <td>{job.id}</td>
                    <td><RunLink id={job.run_id} /></td>
                    <td>{kindLabel(job.kind)}</td>
                    <td><RestaurantLink job={job} /></td>
                    <RestaurantFields job={job} />
                    <td className="muted">{fmtShort(job.created_at, true)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="muted" style={{ padding: '12px 16px', margin: 0 }}>No jobs queued.</p>
        )}
      </Dropdown>

      <Dropdown title={`Failed jobs (latest ${data.failed.length})`} open={data.failed.length > 0}>
        {data.failed.length ? (
          <div className="scroll">
            <table>
              <thead>
                <tr><th>ID</th><th>Run</th><th>Kind</th><th>Worker</th><th>Restaurant</th><RestaurantHeaders /><th>Error</th><th>Finished</th></tr>
              </thead>
              <tbody>
                {data.failed.map((job) => (
                  <tr key={job.id}>
                    <td>{job.id}</td>
                    <td><RunLink id={job.run_id} /></td>
                    <td>{kindLabel(job.kind)}</td>
                    <td><code>{dash(job.worker)}</code></td>
                    <td><RestaurantLink job={job} /></td>
                    <RestaurantFields job={job} />
                    <td><code>{dash(truncate(job.error, 160))}</code></td>
                    <td className="muted">{fmtShort(job.finished_at, true)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="muted" style={{ padding: '12px 16px', margin: 0 }}>No failed jobs.</p>
        )}
      </Dropdown>

      <Dropdown title={`Recently completed jobs (${data.recent_done.length})`}>
        {data.recent_done.length ? (
          <div className="scroll">
            <table>
              <thead><tr><th>ID</th><th>Run</th><th>Kind</th><th>Worker</th><th>Restaurant</th><RestaurantHeaders /><th>Finished</th></tr></thead>
              <tbody>
                {data.recent_done.map((job) => (
                  <tr key={job.id}>
                    <td>{job.id}</td>
                    <td><RunLink id={job.run_id} /></td>
                    <td>{kindLabel(job.kind)}</td>
                    <td><code>{dash(job.worker)}</code></td>
                    <td><RestaurantLink job={job} /></td>
                    <RestaurantFields job={job} />
                    <td className="muted">{fmtShort(job.finished_at, true)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="muted" style={{ padding: '12px 16px', margin: 0 }}>No completed jobs yet.</p>
        )}
      </Dropdown>
    </>
  );
}
