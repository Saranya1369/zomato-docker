import { useEffect, useState } from 'react';
import { getJson, postJson } from '../api/client.js';
import Badge from '../components/Badge.jsx';
import Dropdown from '../components/Dropdown.jsx';
import { dash, fmtShort, shortUuid } from '../utils/format.js';

const cities = [
  'Agra', 'Ahmedabad', 'Ajmer', 'Alappuzha', 'Allahabad', 'Amravati', 'Amritsar',
  'Aurangabad', 'Bengaluru', 'Bhopal', 'Bhubaneswar', 'Chandigarh', 'Chennai',
  'Coimbatore', 'Cuttack', 'Darjeeling', 'Dehradun', 'Delhi NCR', 'Dharamshala',
  'Gangtok', 'Goa', 'Gorakhpur', 'Guntur', 'Guwahati', 'Gwalior', 'Haridwar',
  'Hyderabad', 'Indore', 'Jabalpur', 'Jaipur', 'Jalandhar', 'Jammu', 'Jamnagar',
  'Jamshedpur', 'Jhansi', 'Jodhpur', 'Junagadh', 'Kanpur', 'Khajuraho', 'Khamgaon',
  'Kharagpur', 'Kochi', 'Kolhapur', 'Kolkata', 'Kota', 'Lucknow', 'Ludhiana',
  'Madurai', 'Manali', 'Mangalore', 'Manipal', 'Meerut', 'Mumbai', 'Mussoorie',
  'Mysore', 'Nagpur', 'Nainital', 'Nashik', 'Neemrana', 'Ooty', 'Palakkad',
  'Patiala', 'Patna', 'Puducherry', 'Pune', 'Pushkar', 'Raipur', 'Rajkot',
  'Ranchi', 'Rishikesh', 'Salem', 'Shimla', 'Siliguri', 'Srinagar', 'Surat',
  'Thrissur', 'Tirupati', 'Trichy', 'Trivandrum', 'Udaipur', 'Vadodara',
  'Varanasi', 'Vellore', 'Vijayawada', 'Visakhapatnam',
];

export default function Home() {
  const [runs, setRuns] = useState([]);
  const [locations, setLocations] = useState([]);
  const [activeRun, setActiveRun] = useState(null);
  const [selectedId, setSelectedId] = useState('');
  const [restaurants, setRestaurants] = useState([]);
  const [city, setCity] = useState('');
  const [notice, setNotice] = useState(null);
  const [busy, setBusy] = useState(false);

  const load = async () => {
    try {
      const [runsData, locationsData, queueData] = await Promise.all([
        getJson('/api/runs'),
        getJson('/api/locations?limit=500'),
        getJson('/api/queue?limit=5'),
      ]);
      setRuns(runsData);
      setLocations(locationsData);
      setActiveRun((queueData.active_runs || [])[0] || null);
    } catch (error) {
      setNotice({ type: 'error', text: error.message });
    }
  };

  useEffect(() => {
    load();
    const timer = setInterval(load, 5000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    if (!selectedId) {
      setRestaurants([]);
      return;
    }
    getJson(`/api/locations/${selectedId}/restaurants?limit=500`)
      .then(setRestaurants)
      .catch((error) => setNotice({ type: 'error', text: error.message }));
  }, [selectedId]);

  const startRun = async (event) => {
    event.preventDefault();
    if (!city) return;
    setBusy(true);
    try {
      const run = await postJson('/api/runs', { city });
      window.location.hash = `#/runs/${run.id}`;
    } catch (error) {
      setNotice({ type: 'error', text: error.message });
    } finally {
      setBusy(false);
    }
  };

  const selectedLocation = locations.find((location) => location.id === selectedId);

  return (
    <>
      <h1>Collect restaurants by city</h1>
      <p className="muted">
        Starting a new city cancels any collection that is still running. Start the RQ
        worker with <code>python manage.py worker</code> to process the collection.
        {activeRun ? ` Refreshing every 5s while run #${activeRun.id} is active.` : ''}
      </p>

      {notice ? <ul className="messages"><li className={notice.type}>{notice.text}</li></ul> : null}

      {activeRun ? (
        <div className="card" style={{ marginBottom: '12px' }}>
          <strong>
            Active extraction:
            <a href={`#/runs/${activeRun.id}`}>
              {activeRun.city || activeRun.city_requested} · run #{activeRun.id}
            </a>
            <Badge value={activeRun.status} />
          </strong>
          <div className="muted" style={{ marginTop: '6px' }}>
            {(Number(activeRun.jobs_done) || 0) + (Number(activeRun.jobs_failed) || 0)} / {activeRun.processing_target} restaurants ·
            {activeRun.details_passed} details saved · {activeRun.reviews_saved} reviews saved
          </div>
        </div>
      ) : null}

      <form className="card" onSubmit={startRun}>
        <label htmlFor="city"><strong>Select city</strong></label>
        <select id="city" value={city} onChange={(event) => setCity(event.target.value)} required>
          <option value="" disabled>-- Select a city --</option>
          {cities.map((name) => <option key={name} value={name}>{name}</option>)}
        </select>
        <button type="submit" style={{ marginLeft: '8px' }} disabled={busy}>
          {busy ? 'Starting…' : 'Start collection'}
        </button>
      </form>

      <Dropdown title={`All runs (${runs.length})`} open>
        {runs.length ? (
          <div className="scroll">
            <table>
              <thead>
                <tr>
                  <th>#</th><th>UUID</th><th>City</th><th>Status</th><th>Found</th>
                  <th>Progress</th><th>Details ok / failed</th><th>Reviews saved</th><th>Started</th>
                </tr>
              </thead>
              <tbody>
                {runs.map((run) => (
                  <tr key={run.id}>
                    <td><a href={`#/runs/${run.id}`}>{run.id}</a></td>
                    <td><code>{shortUuid(run.run_uuid)}</code></td>
                    <td><a href={`#/runs/${run.id}`}>{run.city || run.city_requested}</a></td>
                    <td><Badge value={run.status} /></td>
                    <td>{run.discovered}</td>
                    <td>{(Number(run.jobs_done) || 0) + (Number(run.jobs_failed) || 0)} / {run.processing_target}</td>
                    <td>{run.details_passed} / {run.details_failed}</td>
                    <td>{run.reviews_saved}</td>
                    <td className="muted">{fmtShort(run.created_at)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <p className="muted" style={{ padding: '12px 16px', margin: 0 }}>No runs yet.</p>
        )}
      </Dropdown>

      {locations.length ? (
        <Dropdown title="Locations" open>
          <div className="scroll">
            <table>
              <thead>
                <tr><th>Request ID</th><th>City</th><th>Restaurants</th><th /></tr>
              </thead>
              <tbody>
                {locations.map((location) => (
                  <tr key={location.id} style={selectedId === location.id ? { background: '#fff6f6' } : undefined}>
                    <td>
                      <button type="button" className="link-button" onClick={() => setSelectedId(location.id)}>
                        <code>{shortUuid(location.latest_run_uuid || location.id)}</code>
                      </button>
                    </td>
                    <td>
                      <button type="button" className="link-button" onClick={() => setSelectedId(location.id)}>
                        {location.name}
                      </button>
                    </td>
                    <td>{location.restaurants}</td>
                    <td>
                      <a href={`/api/cities/${encodeURIComponent(location.name)}/csv`}>Download CSV</a>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Dropdown>
      ) : null}

      {selectedLocation ? (
        <Dropdown
          title={<>Location extract: {selectedLocation.name} <code style={{ fontSize: '12px', fontWeight: 400 }}>{selectedLocation.id}</code></>}
          open
        >
          {restaurants.length ? (
            <div className="scroll">
              <table>
                <thead>
                  <tr>
                    <th>Name</th><th>Zomato ID</th><th>Request ID</th><th>Rating</th><th>Cuisine</th>
                    <th>Phone</th><th>Address</th><th>Hours</th><th>Reviews</th>
                  </tr>
                </thead>
                <tbody>
                  {restaurants.map((restaurant) => (
                    <tr key={restaurant.id}>
                      <td>
                        <a href={`#/restaurants/${restaurant.id}`}>
                          {restaurant.restaurant_name || restaurant.restaurant_url}
                        </a>
                      </td>
                      <td><code>{dash(restaurant.zomato_restaurant_id)}</code></td>
                      <td><code>{shortUuid(restaurant.request_id || selectedLocation.id)}</code></td>
                      <td>{dash(restaurant.rating)}</td>
                      <td>{dash(restaurant.cuisine)}</td>
                      <td>{dash(restaurant.mobile_number)}</td>
                      <td>{dash(restaurant.address)}{restaurant.postal_code ? ` (${restaurant.postal_code})` : ''}</td>
                      <td>{dash(restaurant.opening_hours)}</td>
                      <td>
                        {restaurant.saved_reviews}
                        <Badge value={restaurant.review_status === 'complete' ? 'completed' : 'in_progress'} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="muted" style={{ padding: '12px 16px', margin: 0 }}>
              No restaurants with details for this location yet.
            </p>
          )}
        </Dropdown>
      ) : null}
    </>
  );
}
