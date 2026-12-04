import { useEffect, useState } from 'react';
import { googleLogout } from '@react-oauth/google';

import Home from './pages/Home.jsx';
import RunDetail from './pages/RunDetail.jsx';
import Jobs from './pages/Jobs.jsx';
import RestaurantDetail from './pages/RestaurantDetail.jsx';
import Login from './pages/Login.jsx';

import { getJson, postJson } from './api/client.js';

const parseRoute = () => {
  const hash = window.location.hash.replace(/^#/, '');
  const [path, query] = hash.split('?');
  const parts = path.split('/').filter(Boolean);

  if (parts[0] === 'runs' && parts[1])
    return { page: 'run', id: Number(parts[1]) };

  if (parts[0] === 'restaurants' && parts[1])
    return { page: 'restaurant', id: Number(parts[1]), runId: new URLSearchParams(query).get('run') };

  if (parts[0] === 'queue')
    return { page: 'jobs' };

  return { page: 'home' };
};

export default function App() {
  const [route, setRoute] = useState(parseRoute);
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');

  useEffect(() => {
    const onHashChange = () => setRoute(parseRoute());
    const onAuthRequired = () => setUser(null);

    window.addEventListener('hashchange', onHashChange);
    window.addEventListener('auth-required', onAuthRequired);

    getJson('/api/auth/me/')
      .then(data => {
        if (data.authenticated) {
          setUser(data.user);
        }
      })
      .catch(err => setError(err.message))
      .finally(() => setLoading(false));

    return () => {
      window.removeEventListener('hashchange', onHashChange);
      window.removeEventListener('auth-required', onAuthRequired);
    };
  }, []);

  const handleLogout = async () => {
    try {
      await postJson('/api/auth/logout/', {});
      googleLogout();
      setUser(null);
      window.location.hash = '#/';
    } catch (err) {
      alert(err.message);
    }
  };

  if (loading) {
    return <p>Checking authentication...</p>;
  }

  if (error) {
    return <p>Authentication error: {error}</p>;
  }

  if (!user) {
    return <Login onLogin={setUser} />;
  }

  return (
    <>
      <header>
        <a href="#/">Zomato Collector</a>

        <nav>
          <a href="#/">Runs</a>
          <a href="#/queue">Jobs</a>
          <span>{user.email}</span>
          <button onClick={handleLogout}>Logout</button>
        </nav>
      </header>

      <main>
        {route.page === 'home' ? <Home /> : null}

        {route.page === 'run'
          ? <RunDetail id={route.id} />
          : null}

        {route.page === 'jobs'
          ? <Jobs />
          : null}

        {route.page === 'restaurant'
          ? <RestaurantDetail id={route.id} runId={route.runId} />
          : null}
      </main>
    </>
  );
}
