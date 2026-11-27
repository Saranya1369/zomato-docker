const months = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];
const pad = (value) => String(value).padStart(2, '0');

const parse = (value) => (value ? new Date(value) : null);

export const dash = (value) => (value === null || value === undefined || value === '' ? '–' : value);

export const truncate = (value, length) => {
  const text = String(value || '');
  return text.length > length ? `${text.slice(0, length)}…` : text;
};

export const fmtShort = (value, seconds = false) => {
  const date = parse(value);
  if (!date) return '';
  const time = seconds
    ? `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`
    : `${pad(date.getHours())}:${pad(date.getMinutes())}`;
  return `${date.getDate()} ${months[date.getMonth()]}, ${time}`;
};

export const fmtTime = (value) => {
  const date = parse(value);
  if (!date) return '';
  return `${pad(date.getHours())}:${pad(date.getMinutes())}:${pad(date.getSeconds())}`;
};

export const fmtFull = (value) => {
  const date = parse(value);
  if (!date) return '';
  return `${date.getDate()} ${months[date.getMonth()]} ${date.getFullYear()}, ${fmtTime(value)}`;
};

export const kindLabel = (kind) => (kind === 'discover' ? 'Discover URLs' : kind === 'restaurant' ? 'Restaurant' : kind || '–');

export const shortUuid = (value) => truncate(value, 8);

export const hasSavedData = (restaurant) => Boolean(
  restaurant?.details_saved &&
  (Number(restaurant.saved_reviews) > 0 ||
    (restaurant.review_status === 'complete' && !Number(restaurant.total_reviews))),
);
