let csrfToken = '';

export const setCsrfToken = (token) => {
  csrfToken = token || '';
};

const apiFetch = async (url, options = {}) => {
  const response = await fetch(url, {
    ...options,
    credentials: 'same-origin',
  });

  const contentType =
    response.headers.get('content-type') || '';

  const payload = contentType.includes('application/json')
    ? await response.json()
    : await response.text();

  if (!response.ok) {
    const message = typeof payload === 'string'
      ? payload
      : payload?.error || payload?.detail || 'Request failed';

    if (response.status === 401) {
      window.dispatchEvent(new Event('auth-required'));
    }

    throw new Error(message);
  }

  if (payload?.csrfToken) {
    setCsrfToken(payload.csrfToken);
  }

  return payload;
};

export const getJson = (path) => apiFetch(path);

export const postJson = async (path, body) => {
  if (!csrfToken) {
    await getJson('/api/auth/me/');
  }

  return apiFetch(path, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      'X-CSRFToken': csrfToken,
    },
    body: JSON.stringify(body),
  });
};
