import { useEffect, useState } from 'react';
import { getJson } from '../api/client.js';
import Badge from '../components/Badge.jsx';
import Dropdown from '../components/Dropdown.jsx';
import { dash, shortUuid } from '../utils/format.js';

export default function RestaurantDetail({ id }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');

  useEffect(() => {
    getJson(`/api/restaurants/${id}`)
      .then(setData)
      .catch((requestError) => setError(requestError.message));
  }, [id]);

  if (error) return <ul className="messages"><li className="error">{error}</li></ul>;
  if (!data) return <p className="muted">Loading…</p>;

  const restaurant = data.restaurant;
  const reviews = data.reviews;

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
              {reviews.length} saved
              <Badge value={restaurant.review_status === 'complete' ? 'completed' : 'in_progress'} />
            </td>
          </tr>
        </tbody>
      </table>

      <Dropdown title={`Reviews (${reviews.length})`} open>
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
      </Dropdown>
    </>
  );
}
