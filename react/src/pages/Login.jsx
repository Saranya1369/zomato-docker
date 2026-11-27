import { useState } from 'react';
import { GoogleLogin } from '@react-oauth/google';
import { postJson } from '../api/client.js';

export default function Login({ onLogin }) {
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  const handleSuccess = async (response) => {
    setError('');
    setLoading(true);

    try {
      const data = await postJson('/api/auth/google/', {
        credential: response.credential,
      });

      onLogin(data.user);
    } catch (err) {
      setError(err.message);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="login-container">
      <div className="login-card">
        <h1>Zomato Collector</h1>

        <p>Sign in to access the scraping dashboard</p>

        {loading ? (
          <p>Signing in...</p>
        ) : (
          <GoogleLogin
            onSuccess={handleSuccess}
            onError={() => setError('Google sign-in failed')}
          />
        )}

        {error && (
          <p className="login-error">{error}</p>
        )}
      </div>
    </div>
  );
}
