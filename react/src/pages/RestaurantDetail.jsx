import { useCallback, useEffect, useState } from 'react';
import { getJson } from '../api/client.js';
import Badge from '../components/Badge.jsx';
import Dropdown from '../components/Dropdown.jsx';
import FailedReviewPages from '../components/FailedReviewPages.jsx';
import { dash, shortUuid } from '../utils/format.js';

export default function RestaurantDetail({ id, runId }) {
  return <RestaurantReviews key={`${id}-${runId}`} id={id} runId={runId} />;
}

function RestaurantReviews({ id, runId }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [refresh, setRefresh] = useState(0);
  const refreshReviews = useCallback(() => setRefresh((value) => value + 1), []);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError('');
    getJson(`/api/restaurants/${id}?page=${page}`)
      .then((payload) => { if (active) setData(payload); })
      .catch((requestError) => { if (active) setError(requestError.message); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [id, page, refresh]);

  if (error) return <ul className="messages"><li className="error">{error}</li></ul>;
  if (!data) return <p className="muted">Loading…</p>;

  const restaurant = data.restaurant;
  const reviews = data.reviews;
  const pagination = data.pagination;

  return (
    <>
      <h1>{restaurant.restaurant_name || restaurant.restaurant_url}</h1>
      <p className="muted">
        {restaurant.location_id ? (
          <a href="#/"><strong>{restaurant.city}</strong></a>
        ) : (
          <strong>{restaurant.city}</strong>
        )}
        {' · '}Request ID: <code>{shortUuid(restaurant.request_id || restaurant.location_id)}</code>
        {' · '}
        <a href={restaurant.restaurant_url} target="_blank" rel="noopener">View on Zomato</a>
      </p>

      <table style={{ marginBottom: '12px' }}>
        <tbody>
          <tr><th style={{ width: 180 }}>Zomato ID</th><td><code>{dash(restaurant.restaurant_id)}</code></td></tr>
          <tr><th style={{ width: 180 }}>Rating</th><td>{dash(restaurant.rating)}</td></tr>
          <tr><th>Cuisine</th><td>{dash(restaurant.cuisine)}</td></tr>
          <tr><th>Phone</th><td>{dash(restaurant.mobile_number)}</td></tr>
          <tr><th>Address</th><td>{dash(restaurant.address)}</td></tr>
          <tr><th>Postal code</th><td>{dash(restaurant.postal_code)}</td></tr>
          <tr><th>Opening hours</th><td>{dash(restaurant.opening_hours)}</td></tr>
          <tr><th>Restaurant UUID</th><td><code>{restaurant.restaurant_uuid}</code></td></tr>
          <tr>
            <th>Reviews</th>
            <td>
              {pagination.total} saved
              <Badge value={restaurant.review_status === 'complete' ? 'completed' : 'in_progress'} />
            </td>
          </tr>
        </tbody>
      </table>

      <FailedReviewPages restaurantId={id} runId={runId} onFinished={refreshReviews} />

      <Dropdown title={`Reviews (${pagination.total})`} open>
        <div aria-busy={loading}>
        {reviews.length ? (
          reviews.map((review) => (
            <div className="card" key={review.id} style={{ marginBottom: '8px' }}>
              <div className="muted" style={{ fontSize: '12px' }}>
                Page {review.page} · #{Number(review.position) + 1}
                {' · '}Request ID: <code>{shortUuid(review.request_id || restaurant.request_id)}</code>
                {' · '}Restaurant UUID: <code>{shortUuid(review.restaurant_uuid || restaurant.restaurant_uuid)}</code>
              </div>
              <div style={{ whiteSpace: 'pre-line' }}>{review.review_text || 'no text'}</div>
            </div>
          ))
        ) : (
          <p className="muted" style={{ margin: 0 }}>No reviews saved.</p>
        )}
        {pagination.total > 0 && (
          <nav aria-label="Review pagination" style={{ display: 'flex', gap: '12px', alignItems: 'center', flexWrap: 'wrap' }}>
            <button type="button" disabled={loading || !pagination.has_previous} onClick={() => setPage(pagination.page - 1)}>Previous</button>
            <span className="muted" role="status">
              {loading ? 'Loading reviews…' : `${pagination.start}–${pagination.end} of ${pagination.total} reviews · Page ${pagination.page} of ${pagination.total_pages}`}
            </span>
            <button type="button" disabled={loading || !pagination.has_next} onClick={() => setPage(pagination.page + 1)}>Next</button>
          </nav>
        )}
        </div>
      </Dropdown>
    </>
  );
}
