const labels = {
  completed: 'Completed',
  complete: 'completed',
  done: 'Success',
  success: 'success',
  processing: 'Processing',
  discovering: 'Discovering',
  running: 'Running',
  queued: 'Queued',
  pending: 'pending',
  in_progress: 'in_progress',
  partial: 'partial',
  failed: 'Failed',
  error: 'Failed',
  producer_failed: 'Failed',
  cancelled: 'Cancelled',
  no_restaurants_found: 'No restaurants found',
};

export default function Badge({ value }) {
  const status = value || '';
  return <span className={`badge b-${status}`}>{labels[status] || status}</span>;
}
